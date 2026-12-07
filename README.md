# 크리마 리뷰 → 구글 머천트 센터 제품 리뷰 피드

크리마 리뷰 API에서 리뷰를 읽어 구글 제품 리뷰 피드(XML 2.4)를 만들고,
GitHub Pages에 올려 구글 머천트 센터가 매일 가져가게 합니다.

```
크리마 Review API → build_feed.py (GitHub Actions, 매일 22:23) → GitHub Pages → 구글 머천트 센터
```

## 설치 순서

### 1. 저장소 만들기
1. GitHub에서 새 저장소를 **Public** 으로 만듭니다. (무료 계정의 GitHub Pages는 공개 저장소에서만 됩니다.)
2. 이 폴더의 파일을 모두 올립니다. `.github` 폴더도 빠뜨리지 마세요.

### 2. 크리마 키 등록 (Secrets)
저장소 **Settings → Secrets and variables → Actions → Secrets 탭 → New repository secret**

| 이름 | 값 |
|---|---|
| `CREMA_APP_ID` | 크리마에서 받은 APP_ID |
| `CREMA_SECRET` | 크리마에서 받은 SECRET |

키는 반드시 Secrets에만 넣으세요. 파일에 직접 적으면 공개 저장소라 누구나 볼 수 있습니다.

### 3. 쇼핑몰 설정 (Variables)
같은 화면의 **Variables 탭 → New repository variable**

| 이름 | 필수 | 예시 | 설명 |
|---|---|---|---|
| `SHOP_NAME` | 필수 | `마이샵` | 쇼핑몰 이름 |
| `PRODUCT_URL_TEMPLATE` | 필수 | `https://www.myshop.co.kr/shop/shopdetail.html?branduid={code}` | 상품 상세 주소. `{code}` 자리에 상품 번호가 들어갑니다 |
| `BRAND_NAME` | 권장 | `마이브랜드` | 모든 상품이 한 브랜드일 때만 입력 |
| `CREMA_START_DATE` | 선택 | `2020-01-01` | 이 날짜부터의 리뷰를 가져옵니다 (기본 2018-01-01) |
| `INCLUDE_THIRD_PARTY` | 선택 | `false` | 스마트스토어 등 외부 채널에서 연동해 온 리뷰 포함 여부 (기본 제외) |

`PRODUCT_URL_TEMPLATE` 확인 방법: 쇼핑몰에서 상품 하나를 열어 주소창의 주소를 복사한 뒤,
상품 번호 부분만 `{code}` 로 바꿉니다. 이 번호가 크리마 관리자의 상품 코드와 같은지도 확인하세요.

### 4. GitHub Pages 켜기
저장소 **Settings → Pages → Build and deployment → Source** 를 **GitHub Actions** 로 선택합니다.

### 5. 첫 실행
저장소 **Actions → 구글 리뷰 피드 생성 → Run workflow** 를 누릅니다.
성공하면 아래 주소에서 피드가 열립니다.

```
https://<깃허브아이디>.github.io/<저장소이름>/product_reviews.xml
```

### 6. 머천트 센터에 등록
머천트 센터 **제품 리뷰 추가 → 파일에서 제품 리뷰 추가 → 파일 링크 입력** 에 위 주소를 넣습니다.
일정은 기본값(24시간마다 오전 12:00)으로 두면 됩니다.

## 바코드(GTIN) 넣기 (선택)
구글은 GTIN이 있을 때 리뷰와 상품을 가장 정확히 맞춥니다. `gtins.csv` 에 상품 번호와 바코드를 적으면 피드에 들어갑니다.

```
code,gtin
118410,8801234567890
```

GTIN이 없는 상품은 상품 번호(SKU), 브랜드, 상품 주소로 매칭을 시도합니다.

## 피드에 들어가는 리뷰
- 전시 중이고, 평점(1~5)과 내용이 있는 리뷰만 들어갑니다.
- 작성자 이름은 첫 글자만 남기고 가립니다 (`홍길동` → `홍**`). 회원 아이디는 넣지 않습니다.
- 외부 채널 연동 리뷰는 기본으로 제외합니다. 구글 정책상 직접 수집하지 않은 리뷰는 문제가 될 수 있어서입니다.
- 매번 전체 리뷰를 새로 만들기 때문에, 크리마에서 숨기거나 삭제한 리뷰는 다음 날 피드에서 빠집니다.

## 문제가 생겼을 때
- **Actions 실행이 빨간색**: 실행 기록의 "피드 만들기" 단계 메시지를 확인하세요. 실패하면 새 피드를 올리지 않으므로 기존 피드는 그대로 남습니다.
- **토큰 발급 실패(401)**: `CREMA_APP_ID`, `CREMA_SECRET` 값을 다시 확인하세요.
- **머천트 센터에서 상품 매칭이 안 됨**: `PRODUCT_URL_TEMPLATE` 로 만들어진 주소가 실제 상품 페이지로 열리는지, 머천트 센터 상품 피드의 주소·ID와 같은 형식인지 확인하세요.
- 실행 결과 요약은 `https://<깃허브아이디>.github.io/<저장소이름>/status.json` 에서 볼 수 있습니다.

## 내 컴퓨터에서 실행해 보기
```
export CREMA_APP_ID=... CREMA_SECRET=...
export SHOP_NAME=마이샵
export PRODUCT_URL_TEMPLATE='https://www.myshop.co.kr/shop/shopdetail.html?branduid={code}'
python build_feed.py          # public/product_reviews.xml 생성
python -m unittest test_build_feed.py
```
