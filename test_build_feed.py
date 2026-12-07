"""build_feed.py 동작 확인용 테스트 (크리마 API 호출 없이 가짜 데이터 사용).

실행: python -m unittest test_build_feed.py
"""

import unittest
from datetime import date
from unittest import mock

import build_feed


def review(review_id, **overrides):
    base = {
        "id": review_id,
        "display": True,
        "user_name": "홍길동",
        "message": "배송 빠르고 좋아요 & <만족>",
        "score": 5,
        "created_at": "2026-11-09T22:22:29.000+09:00",
        "product_code": "118410",
    }
    base.update(overrides)
    return base


class SelectTest(unittest.TestCase):
    def test_filters(self):
        reviews = [
            review(1),
            review(2, display=False),
            review(3, score=0),
            review(4, message="  "),
            review(5, product_code=None),
            review(6, third_party_name="smartstore"),
        ]
        selected, skipped = build_feed.select_reviews(reviews, include_third_party=False)
        self.assertEqual([r["id"] for r in selected], [1])
        self.assertEqual(sum(skipped.values()), 5)
        selected, _ = build_feed.select_reviews(reviews, include_third_party=True)
        self.assertEqual([r["id"] for r in selected], [1, 6])


class FeedTest(unittest.TestCase):
    def test_structure_and_order(self):
        tree = build_feed.build_feed(
            [review(7, message="좋아요\x0b!")],
            shop_name="테스트몰",
            url_template="https://shop.example/shop/shopdetail.html?branduid={code}",
            brand="테스트브랜드",
            product_names={"118410": "앙팡 블라우스"},
            gtins={"118410": "8801234567890"},
        )
        root = tree.getroot()
        self.assertEqual([c.tag for c in root], ["version", "publisher", "reviews"])
        item = root.find("reviews/review")
        self.assertEqual(
            [c.tag for c in item],
            [
                "review_id",
                "reviewer",
                "review_timestamp",
                "content",
                "review_url",
                "ratings",
                "products",
            ],
        )
        self.assertEqual(item.findtext("reviewer/name"), "홍**")
        self.assertEqual(item.findtext("content"), "좋아요!")
        self.assertEqual(item.find("review_url").get("type"), "group")
        product = item.find("products/product")
        self.assertEqual(
            [c.tag for c in product], ["product_ids", "product_name", "product_url"]
        )
        self.assertEqual(
            [c.tag for c in product.find("product_ids")], ["gtins", "skus", "brands"]
        )
        self.assertEqual(
            product.findtext("product_url"),
            "https://shop.example/shop/shopdetail.html?branduid=118410",
        )

    def test_anonymous_and_masking(self):
        self.assertEqual(build_feed.mask_name("김*수"), "김*수")
        self.assertEqual(build_feed.mask_name("a"), "a")
        tree = build_feed.build_feed(
            [review(8, user_name="")],
            shop_name="몰",
            url_template="https://s.example/p/{code}",
        )
        name = tree.getroot().find("reviews/review/reviewer/name")
        self.assertEqual(name.get("is_anonymous"), "true")


class PagingTest(unittest.TestCase):
    def test_windows_and_split(self):
        client = build_feed.CremaClient("id", "secret")
        client.token = "t"
        calls = []

        def fake_get(path, params=None):
            calls.append((params["start_date"], params["end_date"], params["page"]))
            start = date.fromisoformat(params["start_date"])
            end = date.fromisoformat(params["end_date"])
            # 2026-01-01~01-30 창은 30페이지를 꽉 채워 분할을 유도한다.
            if (end - start).days == 29 and start == date(2026, 1, 1):
                return [{"id": f"big-{params['page']}-{i}"} for i in range(100)]
            if params["page"] == 1:
                return [{"id": f"{params['start_date']}-{i}"} for i in range(3)]
            return []

        with mock.patch.object(client, "get", side_effect=fake_get):
            reviews = client.all_reviews(date(2026, 1, 1), date(2026, 3, 10))

        starts = sorted({c[0] for c in calls})
        self.assertIn("2026-01-01", starts)   # 첫 창
        self.assertIn("2026-01-16", starts)   # 분할된 뒤쪽 절반
        self.assertIn("2026-01-31", starts)   # 두 번째 창
        self.assertIn("2026-03-02", starts)   # 세 번째 창
        # 분할 2개 + 이후 창 2개, 각 3개씩 (잘린 3000개 묶음도 중복 제거되어 포함)
        ids = {r["id"] for r in reviews}
        self.assertEqual(len([i for i in ids if not str(i).startswith("big")]), 12)


if __name__ == "__main__":
    unittest.main()
