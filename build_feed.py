#!/usr/bin/env python3
"""크리마 리뷰 -> 구글 머천트 센터 제품 리뷰 피드(XML 2.4) 생성기.

크리마 Review API에서 전체 리뷰를 읽어 구글 제품 리뷰 피드 형식의
XML 파일을 만든다. 외부 라이브러리 없이 파이썬 표준 라이브러리만 쓴다.

설정은 모두 환경 변수로 받는다 (README.md 참고).
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

API_BASE = os.environ.get("CREMA_API_BASE", "https://api.cre.ma").rstrip("/")
PAGE_LIMIT = 100          # 크리마 API: 한 페이지 최대 100개
MAX_PAGES = 30            # 크리마 API: 최대 30페이지까지만 조회 가능
WINDOW_DAYS = 30          # 크리마 API: 조회 기간은 최대 45일
REQUEST_PAUSE = 0.25      # 호출 사이 대기(초)
KST = timezone(timedelta(hours=9))

SCHEMA_URL = (
    "http://www.google.com/shopping/reviews/schema/product/2.4/product_reviews.xsd"
)
# XML 1.0에서 허용되지 않는 제어 문자
_INVALID_XML = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]"
)


class ConfigError(Exception):
    pass


def _is_past_last_page(error: Exception) -> bool:
    """마지막 페이지를 넘겨 요청했을 때 크리마가 돌려주는 오류인지 확인."""
    return "exceeds total pages" in str(error)


def env(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        if required:
            raise ConfigError(f"환경 변수 {name} 이(가) 설정되지 않았습니다.")
        return default or ""
    return value


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    return value in ("1", "true", "yes", "y", "on")


# --------------------------------------------------------------------------
# 크리마 API
# --------------------------------------------------------------------------
class CremaClient:
    def __init__(self, app_id: str, secret: str):
        self.app_id = app_id
        self.secret = secret
        self.token = ""

    def _open(self, request: urllib.request.Request) -> bytes:
        """재시도 포함 HTTP 호출. 오류 메시지에 토큰이 든 URL을 남기지 않는다."""
        last_error = "알 수 없는 오류"
        for attempt in range(5):
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return response.read()
            except urllib.error.HTTPError as error:
                if error.code == 401:
                    raise
                if error.code == 429 or error.code >= 500:
                    last_error = f"HTTP {error.code}"
                else:
                    # 크리마가 돌려준 오류 설명을 함께 보여준다 (토큰은 가린다).
                    try:
                        detail = error.read().decode("utf-8", "replace")[:400]
                    except Exception:
                        detail = ""
                    if self.token:
                        detail = detail.replace(self.token, "***")
                    detail = " ".join(detail.split())
                    raise RuntimeError(
                        f"크리마 API 오류: HTTP {error.code} {detail}".rstrip()
                    ) from None
            except (urllib.error.URLError, TimeoutError) as error:
                last_error = type(error).__name__
            time.sleep(2 ** attempt)
        raise RuntimeError(f"크리마 API 호출에 계속 실패했습니다 ({last_error}).")

    def authenticate(self) -> None:
        body = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": self.app_id,
                "client_secret": self.secret,
            }
        ).encode()
        request = urllib.request.Request(f"{API_BASE}/oauth/token", data=body)
        try:
            payload = json.loads(self._open(request))
        except urllib.error.HTTPError:
            raise RuntimeError(
                "크리마 토큰 발급 실패(401). CREMA_APP_ID / CREMA_SECRET 을 확인하세요."
            ) from None
        self.token = payload.get("access_token", "")
        if not self.token:
            raise RuntimeError("크리마 토큰 응답에 access_token 이 없습니다.")

    def get(self, path: str, params: dict | None = None):
        if not self.token:
            self.authenticate()
        for retry in (False, True):
            query = dict(params or {})
            query["access_token"] = self.token
            url = f"{API_BASE}{path}?{urllib.parse.urlencode(query)}"
            try:
                data = self._open(urllib.request.Request(url))
                time.sleep(REQUEST_PAUSE)
                return json.loads(data)
            except RuntimeError as error:
                # 어떤 요청에서 실패했는지 알 수 있게 조건을 덧붙인다 (토큰 제외).
                shown = ", ".join(f"{k}={v}" for k, v in (params or {}).items())
                raise RuntimeError(f"{error} [요청: {path} {shown}]") from None
            except urllib.error.HTTPError:
                if retry:
                    raise RuntimeError("크리마 API 인증 실패(401).") from None
                self.authenticate()  # 토큰 만료 시 한 번 재발급
        return None

    # -- 리뷰 ---------------------------------------------------------------
    def _reviews_in_range(self, start: date, end: date) -> tuple[list, bool]:
        """start~end(포함) 리뷰. 30페이지를 꽉 채우면 잘렸다고 보고 True 반환."""
        collected: list = []
        for page in range(1, MAX_PAGES + 1):
            try:
                batch = self.get(
                    "/v1/reviews",
                    {
                        "limit": PAGE_LIMIT,
                        "page": page,
                        "start_date": start.isoformat(),
                        "end_date": end.isoformat(),
                    },
                )
            except RuntimeError as error:
                # 리뷰 수가 정확히 100의 배수면 다음 페이지가 없어서
                # 크리마가 400(exceeds total pages)을 돌려준다. 끝으로 본다.
                if page > 1 and _is_past_last_page(error):
                    return collected, False
                raise
            if not isinstance(batch, list):
                raise RuntimeError("크리마 리뷰 응답 형식이 예상과 다릅니다.")
            collected.extend(batch)
            if len(batch) < PAGE_LIMIT:
                return collected, False
        return collected, True

    def reviews_between(self, start: date, end: date) -> list:
        reviews, truncated = self._reviews_in_range(start, end)
        if not truncated:
            return reviews
        if start == end:
            print(
                f"경고: {start} 하루 리뷰가 {PAGE_LIMIT * MAX_PAGES}개를 넘어 일부만 가져왔습니다.",
                file=sys.stderr,
            )
            return reviews
        # 기간을 반으로 나눠 다시 조회
        middle = start + (end - start) // 2
        return self.reviews_between(start, middle) + self.reviews_between(
            middle + timedelta(days=1), end
        )

    def all_reviews(self, first_day: date, last_day: date) -> list:
        by_id: dict = {}
        cursor = first_day
        while cursor <= last_day:
            window_end = min(cursor + timedelta(days=WINDOW_DAYS - 1), last_day)
            window = self.reviews_between(cursor, window_end)
            for review in window:
                by_id[review.get("id")] = review
            print(f"  {cursor} ~ {window_end}: {len(window)}개", flush=True)
            cursor = window_end + timedelta(days=1)
        return list(by_id.values())

    # -- 상품 ---------------------------------------------------------------
    def product_names(self) -> dict:
        """상품 code -> 상품명. 실패해도 피드는 만들 수 있으므로 빈 dict 허용."""
        names: dict = {}
        page = 1
        while page <= 2000:
            try:
                batch = self.get("/v1/products", {"limit": PAGE_LIMIT, "page": page})
            except RuntimeError as error:
                if page > 1 and _is_past_last_page(error):
                    break
                raise
            if not isinstance(batch, list) or not batch:
                break
            for product in batch:
                code = str(product.get("code") or "").strip()
                if code:
                    names[code] = (product.get("name") or "").strip()
            if len(batch) < PAGE_LIMIT:
                break
            page += 1
        return names


# --------------------------------------------------------------------------
# 변환
# --------------------------------------------------------------------------
def clean_text(value) -> str:
    return _INVALID_XML.sub("", str(value or "")).strip()


def simplify_url(url: str) -> str:
    """상품 주소에서 상품 번호(branduid) 외의 파라미터를 뺀다.

    주소에 '&current_category=' 처럼 '&' 뒤에 특수문자 이름(curren 등)으로
    읽힐 수 있는 글자가 오면 구글이 리뷰에 "불필요한 태그"가 있다고 표시한다.
    상품 번호만 남기면 '&' 자체가 없어진다.
    """
    parts = urllib.parse.urlsplit(url)
    values = urllib.parse.parse_qs(parts.query).get("branduid")
    if not values:
        return url
    query = urllib.parse.urlencode({"branduid": values[0]})
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def mask_name(name: str) -> str:
    """작성자 이름 가리기: '홍길동' -> '홍**'. 이미 가려져 있으면 그대로 둔다."""
    name = clean_text(name)
    if not name or "*" in name:
        return name
    if len(name) == 1:
        return name
    return name[0] + "*" * (len(name) - 1)


def load_gtins(path: str) -> dict:
    """gtins.csv (code,gtin) 을 읽는다. 파일이 없으면 빈 dict."""
    gtins: dict = {}
    if not os.path.exists(path):
        return gtins
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            code = (row.get("code") or "").strip()
            gtin = re.sub(r"\D", "", row.get("gtin") or "")
            if code and gtin:
                gtins[code] = gtin
    return gtins


def load_product_overrides(path: str) -> dict:
    """products.csv 를 읽는다. 머천트 센터 상품 데이터와 값을 맞추기 위한 표.

    열: code(크리마 상품 번호, 필수), sku(머천트 센터 제품 ID), gtin, brand, mpn, url
    빈 칸은 기본값을 쓴다. 파일이 없으면 빈 dict.
    """
    overrides: dict = {}
    if not os.path.exists(path):
        return overrides
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            code = row.get("code", "")
            if not code:
                continue
            overrides[code] = {
                "sku": row.get("sku", ""),
                "gtin": re.sub(r"\D", "", row.get("gtin", "")),
                "brand": row.get("brand", ""),
                "mpn": row.get("mpn", ""),
                "url": row.get("url", ""),
            }
    return overrides


def select_reviews(reviews: list, include_third_party: bool) -> tuple[list, dict]:
    """구글에 보낼 수 있는 리뷰만 고른다. 제외 사유별 개수도 함께 반환."""
    skipped = {"숨김": 0, "평점 없음": 0, "내용 없음": 0, "상품코드 없음": 0, "외부 채널": 0}
    selected = []
    for review in reviews:
        if review.get("display") is False:
            skipped["숨김"] += 1
        elif not isinstance(review.get("score"), int) or not 1 <= review["score"] <= 5:
            skipped["평점 없음"] += 1
        elif not clean_text(review.get("message")):
            skipped["내용 없음"] += 1
        elif not str(review.get("product_code") or "").strip():
            skipped["상품코드 없음"] += 1
        elif review.get("third_party_name") and not include_third_party:
            skipped["외부 채널"] += 1
        else:
            selected.append(review)
    selected.sort(key=lambda item: item.get("id") or 0)
    return selected, skipped


def build_feed(
    reviews: list,
    *,
    shop_name: str,
    url_template: str,
    brand: str = "",
    product_names: dict | None = None,
    gtins: dict | None = None,
    overrides: dict | None = None,
) -> ET.ElementTree:
    product_names = product_names or {}
    gtins = gtins or {}
    overrides = overrides or {}

    feed = ET.Element(
        "feed",
        {
            "xmlns:vc": "http://www.w3.org/2007/XMLSchema-versioning",
            "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "xsi:noNamespaceSchemaLocation": SCHEMA_URL,
        },
    )
    ET.SubElement(feed, "version").text = "2.4"
    publisher = ET.SubElement(feed, "publisher")
    ET.SubElement(publisher, "name").text = shop_name
    reviews_el = ET.SubElement(feed, "reviews")

    # 요소 순서는 구글 스키마가 정한 순서를 그대로 따라야 한다.
    for review in reviews:
        code = str(review["product_code"]).strip()
        extra = overrides.get(code, {})
        product_url = simplify_url(
            extra.get("url")
            or url_template.replace("{code}", urllib.parse.quote(code, safe=""))
        )
        gtin = extra.get("gtin") or gtins.get(code, "")
        product_brand = extra.get("brand") or brand
        mpn = extra.get("mpn", "")
        sku = extra.get("sku") or code

        item = ET.SubElement(reviews_el, "review")
        ET.SubElement(item, "review_id").text = str(review["id"])

        reviewer = ET.SubElement(item, "reviewer")
        name = mask_name(review.get("user_name"))
        if name:
            ET.SubElement(reviewer, "name").text = name
        else:
            ET.SubElement(reviewer, "name", {"is_anonymous": "true"}).text = "Anonymous"

        ET.SubElement(item, "review_timestamp").text = clean_text(review.get("created_at"))
        ET.SubElement(item, "content").text = clean_text(review.get("message"))
        ET.SubElement(item, "review_url", {"type": "group"}).text = product_url

        ratings = ET.SubElement(item, "ratings")
        ET.SubElement(ratings, "overall", {"min": "1", "max": "5"}).text = str(
            review["score"]
        )

        products = ET.SubElement(item, "products")
        product = ET.SubElement(products, "product")
        ids = ET.SubElement(product, "product_ids")
        # 순서 고정: gtins, mpns, skus, brands
        if gtin:
            ET.SubElement(ET.SubElement(ids, "gtins"), "gtin").text = gtin
        if mpn:
            ET.SubElement(ET.SubElement(ids, "mpns"), "mpn").text = mpn
        ET.SubElement(ET.SubElement(ids, "skus"), "sku").text = sku
        # 브랜드는 MPN과 짝일 때만 넣는다. 브랜드만 있으면 구글이
        # "불필요한 태그"로 표시하고 리뷰를 '검토 필요'에 남겨 둔다.
        if product_brand and mpn:
            ET.SubElement(ET.SubElement(ids, "brands"), "brand").text = product_brand
        product_name = clean_text(product_names.get(code))
        if product_name:
            ET.SubElement(product, "product_name").text = product_name
        ET.SubElement(product, "product_url").text = product_url

    tree = ET.ElementTree(feed)
    ET.indent(tree, space="  ")
    return tree


# --------------------------------------------------------------------------
# 실행
# --------------------------------------------------------------------------
def main() -> int:
    try:
        app_id = env("CREMA_APP_ID", required=True)
        secret = env("CREMA_SECRET", required=True)
        shop_name = env("SHOP_NAME", required=True)
        url_template = env("PRODUCT_URL_TEMPLATE", required=True)
        if "{code}" not in url_template:
            raise ConfigError("PRODUCT_URL_TEMPLATE 에 {code} 가 들어 있어야 합니다.")
        try:
            first_day = date.fromisoformat(env("CREMA_START_DATE", "2018-01-01"))
        except ValueError:
            raise ConfigError("CREMA_START_DATE 는 2020-01-31 같은 형식이어야 합니다.")
    except ConfigError as error:
        print(f"설정 오류: {error}", file=sys.stderr)
        return 2

    brand = env("BRAND_NAME")
    include_third_party = env_bool("INCLUDE_THIRD_PARTY", False)
    output_path = env("OUTPUT_PATH", "public/product_reviews.xml")
    gtin_path = env("GTIN_FILE", "gtins.csv")
    today = datetime.now(KST).date()

    client = CremaClient(app_id, secret)
    try:
        print(f"크리마 리뷰 조회: {first_day} ~ {today}", flush=True)
        raw_reviews = client.all_reviews(first_day, today)
        print(f"  가져온 리뷰: {len(raw_reviews)}개")
        try:
            names = client.product_names()
            print(f"  상품명: {len(names)}개")
        except RuntimeError as error:
            names = {}
            print(f"  상품명 조회 실패(상품명 없이 진행): {error}", file=sys.stderr)
    except RuntimeError as error:
        print(f"오류: {error}", file=sys.stderr)
        return 1

    reviews, skipped = select_reviews(raw_reviews, include_third_party)
    for reason, count in skipped.items():
        if count:
            print(f"  제외({reason}): {count}개")
    if not reviews:
        print("오류: 피드에 넣을 리뷰가 0개입니다. 기존 피드를 유지합니다.", file=sys.stderr)
        return 1

    gtins = load_gtins(gtin_path)
    overrides = load_product_overrides(env("PRODUCT_FILE", "products.csv"))
    tree = build_feed(
        reviews,
        shop_name=shop_name,
        url_template=url_template,
        brand=brand,
        product_names=names,
        gtins=gtins,
        overrides=overrides,
    )

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    tree.write(output_path, encoding="UTF-8", xml_declaration=True)

    def _code(r):
        return str(r["product_code"]).strip()

    with_gtin = sum(
        1 for r in reviews if overrides.get(_code(r), {}).get("gtin") or _code(r) in gtins
    )
    mapped = sum(1 for r in reviews if _code(r) in overrides)
    status = {
        "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "reviews_in_feed": len(reviews),
        "reviews_with_gtin": with_gtin,
        "reviews_mapped_to_merchant_products": mapped,
        "products_reviewed": len({str(r["product_code"]).strip() for r in reviews}),
    }
    status_path = os.path.join(os.path.dirname(output_path) or ".", "status.json")
    with open(status_path, "w", encoding="utf-8") as handle:
        json.dump(status, handle, ensure_ascii=False, indent=2)

    print(
        f"피드 생성 완료: {output_path} (리뷰 {len(reviews)}개, "
        f"products.csv 매핑 {mapped}개, GTIN 포함 {with_gtin}개)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
