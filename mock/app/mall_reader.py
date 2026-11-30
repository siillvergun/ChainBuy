"""실제 쇼핑몰 상품 페이지 읽기.

쿠팡·스마트스토어는 서버 접근을 막아서 읽을 수 없고, 11번가만 상품 페이지를 읽는다.
읽지 못하면 None을 돌려주고, 호출한 쪽이 데모 상품으로 대신한다.
"""

import html
import re

import httpx

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9",
}

# 11번가 카테고리 경로(예: "커피/생수/음료>생수>국산생수")에 이 단어가 있으면 그 카테고리로 본다
CATEGORY_KEYWORDS = [
    ("음료", ["음료", "생수", "커피", "차/"]),
    ("반려동물", ["반려", "애완", "고양이", "강아지"]),
    ("육아", ["출산", "유아", "육아", "기저귀"]),
    ("뷰티", ["뷰티", "화장품", "스킨", "향수"]),
    ("건강", ["건강", "영양제", "비타민"]),
    ("캠핑", ["캠핑", "등산"]),
    ("주방", ["주방", "조리"]),
    ("스포츠", ["스포츠", "헬스", "골프"]),
    ("패션", ["패션", "의류", "신발", "잡화"]),
    ("디지털", ["디지털", "휴대폰", "컴퓨터", "노트북", "음향"]),
    ("가전", ["가전", "냉장고", "세탁기", "청소기"]),
    ("문구", ["문구", "사무", "도서"]),
    ("식품", ["식품", "과일", "정육", "간식", "쌀"]),
]


def _meta(page: str, prop: str) -> str | None:
    found = re.search(rf'<meta property="{prop}" content="([^"]*)"', page)
    return html.unescape(found.group(1)) if found else None


def _category(path: str) -> str:
    for category, keywords in CATEGORY_KEYWORDS:
        if any(word in path for word in keywords):
            return category
    return "생활"


def read_11st(url: str) -> dict | None:
    """11번가 상품 페이지 → {name, category, options, price}. 읽지 못하면 None"""
    try:
        res = httpx.get(url, headers=BROWSER_HEADERS, timeout=10, follow_redirects=True)
    except httpx.HTTPError:
        return None
    if res.status_code != 200:
        return None

    title = _meta(res.text, "og:title")
    description = _meta(res.text, "og:description")  # "카테고리 경로, 가격 : 24,600원"
    if not title or not description:
        return None
    price_match = re.search(r"가격\s*:\s*([\d,]+)원", description)
    if not price_match:
        return None

    name = title.removeprefix("[11번가]").strip()[:60]
    category_path = description.split(",")[0]
    price = int(price_match.group(1).replace(",", ""))
    return {"name": name, "category": _category(category_path), "options": ["기본"], "price": price}
