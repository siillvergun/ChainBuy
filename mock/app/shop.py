"""mock 쇼핑몰 (허용 쇼핑몰 = demo-mall)

- 허용 쇼핑몰 링크(쿠팡·스마트스토어·11번가)를 이 mock 상품으로 매핑한다
  (11번가는 실제 상품 페이지를 읽고, 자동 접근을 막는 쿠팡·스마트스토어는 데모 상품으로 대신한다)
- AI 에이전트가 읽는 상품 화면(HTML)과 JSON을 준다
- 데모용으로 가격·재고를 바꿀 수 있다 (가격 상승·품절 시나리오)
- 주문은 카드로만 받고, 카드 발급사에 결제 승인을 요청한다
"""

import hashlib
import html
import secrets
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import card_issuer, store
from .mall_reader import read_11st
from .config import settings

router = APIRouter(prefix="/shop", tags=["쇼핑몰"])


def _key(url: str) -> str:
    return url.split("?")[0].rstrip("/")


class LookupIn(BaseModel):
    url: str
    name: str = ""
    option: str = ""
    price: int = Field(default=0, ge=0)  # 처음 보는 링크면 이 값으로 상품을 만든다 (0이면 카탈로그 가격)


# 처음 보는 링크에 붙일 데모 상품 (이름, 카테고리, 옵션, 기준 가격).
# 실제 쇼핑몰은 자동 접근이 막혀 있어서, mock 쇼핑몰이 링크마다 이 중 하나를 정해 준다
CATALOG = [
    ("제주 삼다수 2L 12병", "음료", ["2L × 12병", "500mL × 40병"], 12_900),
    ("대용량 세탁 세제 4L 4개", "생활", ["무향", "라벤더향"], 32_900),
    ("무선 블루투스 이어폰", "디지털", ["화이트", "블랙"], 49_900),
    ("캠핑 접이식 의자", "캠핑", ["베이지", "카키"], 39_900),
    ("스페셜티 원두 1kg", "식품", ["홀빈", "핸드드립 분쇄"], 28_900),
    ("무선 핸디 청소기", "가전", ["기본", "추가 배터리 포함"], 89_000),
    ("고양이 두부 모래 7L 4개", "반려동물", ["오리지널", "녹차"], 24_900),
    ("팬티형 기저귀 대형 4팩", "육아", ["남아", "여아"], 54_900),
    ("저자극 선크림 50mL 3개", "뷰티", ["기본"], 27_900),
    ("요가 매트 10mm", "스포츠", ["퍼플", "그레이"], 19_900),
    ("스테인리스 프라이팬 28cm", "주방", ["28cm", "24cm + 28cm 세트"], 35_900),
    ("종합비타민 180정", "건강", ["기본"], 31_900),
]


# 시연용으로 실제 상품 정보를 미리 등록해 둔 링크. 쇼핑몰이 서버 접근을 막아도 실제와 같은 이름·가격이 나온다
# (키는 쿼리·www 를 뺀 주소)
REGISTERED_ITEMS = {
    "https://11st.co.kr/products/4357378610": {
        "name": "몽베스트 위드어스 (무라벨) 생수 500mLx80병",
        "category": "음료",
        "options": ["기본"],
        "price": 24_600,
    },
    "https://domeggook.com/50754460": {
        "name": "프리미엄 홍일병 대용량 핫팩 100g 손난로",
        "category": "캠핑",
        "options": ["1매"],
        "price": 270,
    },
}
REGISTERED_ITEMS["https://domeggook.com/Sl7hX3"] = REGISTERED_ITEMS["https://domeggook.com/50754460"]  # 도매꾹 단축 링크


def _registered_item(key: str) -> dict | None:
    item = REGISTERED_ITEMS.get(key.replace("://www.", "://"))
    return {**item, "options": list(item["options"])} if item else None


def _catalog_item(key: str) -> dict:
    """처음 보는 링크의 상품: 링크마다 항상 같은 상품·가격 (가격은 기준 가격 ±10%, 100원 단위)"""
    digest = int(hashlib.sha256(key.encode()).hexdigest(), 16)
    name, category, options, base_price = CATALOG[digest % len(CATALOG)]
    percent = (digest // len(CATALOG)) % 21 - 10  # -10 ~ +10
    price = round(base_price * (100 + percent) / 100 / 100) * 100
    return {"name": name, "category": category, "options": list(options), "price": price}


def _item_for(key: str) -> dict:
    """링크의 상품 정보: 미리 등록한 링크 → 11번가 실제 페이지 → 데모 상품 순서로 정한다"""
    registered = _registered_item(key)
    if registered:
        return registered
    if "11st.co.kr" in key:
        real_item = read_11st(key)
        if real_item:
            return real_item
    return _catalog_item(key)


def _find(key: str) -> dict | None:
    return next((x for x in store.table("products").values() if x["url"] == key), None)


@router.get("/api/quote")
def quote(url: str):
    """링크 → 상품명·카테고리·옵션·가격·재고 (상품을 만들지 않는다). 공구 제안 화면이 이 값으로 폼을 채운다"""
    key = _key(url)
    p = _find(key)
    if p:
        item = _catalog_item(key)
        return {"name": p["name"], "category": p.get("category", item["category"]), "options": p["options"], "price": p["price"], "inStock": p["stock"] > 0}
    return {**_item_for(key), "inStock": True}


@router.post("/api/lookup")
def lookup(body: LookupIn):
    """허용 쇼핑몰 링크 → mock 상품 (없으면 만든다)"""
    products = store.table("products")
    key = _key(body.url)
    p = _find(key)
    if not p:
        pid = f"p_{secrets.token_hex(4)}"
        item = _item_for(key)
        options = item["options"]
        if body.option and body.option not in options:
            options.append(body.option)  # 예전 제안(옵션을 직접 입력하던 때)과의 호환
        p = {
            "id": pid,
            "url": key,
            "name": body.name or item["name"],
            "category": item["category"],
            "options": options,
            "price": body.price or item["price"],
            "stock": 100,
        }
        products[pid] = p
        store.save()
    return p


@router.get("/api/products/{pid}")
def product(pid: str):
    p = store.table("products").get(pid)
    if not p:
        raise HTTPException(404, "상품이 없어요")
    return p


class PatchIn(BaseModel):
    price: int | None = Field(default=None, gt=0)
    stock: int | None = Field(default=None, ge=0)


@router.patch("/api/products/{pid}")
def patch_product(pid: str, body: PatchIn):
    """데모 조작: 가격 상승·품절 만들기"""
    p = product(pid)
    if body.price is not None:
        p["price"] = body.price
    if body.stock is not None:
        p["stock"] = body.stock
    store.save()
    return p


@router.get("/products/{pid}", response_class=HTMLResponse)
def product_page(pid: str):
    """AI 에이전트가 읽는 상품 화면 (일반 쇼핑몰 페이지 흉내)"""
    p = product(pid)
    stock = "품절" if p["stock"] <= 0 else f"재고 {p['stock']}개"
    opts = "".join(f"<option>{html.escape(o)}</option>" for o in p["options"])
    return f"""<!doctype html><meta charset="utf-8"><title>{html.escape(p['name'])}</title>
<body style="font-family:sans-serif;max-width:640px;margin:40px auto">
<p style="color:#999">DEMO MALL</p><h1>{html.escape(p['name'])}</h1>
<p class="price" style="font-size:28px;font-weight:700">{p['price']:,}원</p>
<p class="stock">{stock}</p><label>옵션 <select>{opts}</select></label></body>"""


@router.get("/view", response_class=HTMLResponse)
def product_page_by_link(url: str):
    """링크로 상품 화면 보기. 공구 화면의 '데모 쇼핑몰 상품 페이지'가 여기로 연결된다 (처음 보는 링크면 상품을 만든다)"""
    p = lookup(LookupIn(url=url))
    return product_page(p["id"])


class CardIn(BaseModel):
    number: str
    cvc: str
    exp: str


class OrderIn(BaseModel):
    productId: str
    option: str = ""
    qty: int = Field(gt=0)
    card: CardIn
    shippingNote: str = ""  # 받는 곳 (데모에서는 공구 단위 일괄 배송으로 처리)


@router.post("/api/orders", status_code=201)
def order(body: OrderIn):
    p = product(body.productId)
    if p["stock"] < body.qty:
        raise HTTPException(409, "재고가 부족해요")
    amount = p["price"] * body.qty
    approval = card_issuer.authorize(body.card.number, body.card.cvc, body.card.exp, amount, settings().merchant_id)
    p["stock"] -= body.qty
    oid = f"ORD-{int(time.time())}-{secrets.token_hex(3).upper()}"
    store.table("orders")[oid] = {
        "orderId": oid,
        "productId": p["id"],
        "qty": body.qty,
        "amount": amount,
        "approvalId": approval["approvalId"],
        "cardId": approval["cardId"],
        "status": "ordered",  # ordered | cancelled
        "createdAt": int(time.time() * 1000),
    }
    store.save()
    return store.table("orders")[oid]


@router.get("/api/orders")
def orders_for_group(groupId: int):
    """공구 번호로 주문 찾기 (주문 카드가 그 공구용으로 발급된 것). 에이전트가 주문 응답을 놓쳤을 때 이어서 처리하려고 쓴다"""
    cards = store.table("cards")
    group_card_ids = {cid for cid, c in cards.items() if c.get("groupId") == groupId}
    found = [o for o in store.table("orders").values() if o.get("cardId") in group_card_ids and o.get("status") == "ordered"]
    return sorted(found, key=lambda o: o["createdAt"])


@router.post("/api/orders/{oid}/cancel")
def cancel_order(oid: str):
    """데모 조작: 주문 취소 → 결제 금액을 카드로 환불 → 카드 발급사가 컨트랙트로 돌려준다 (PB-06)"""
    o = store.table("orders").get(oid)
    if not o:
        raise HTTPException(404, "주문이 없어요")
    if o.get("status") == "cancelled":
        raise HTTPException(409, "이미 취소된 주문이에요")
    card_issuer.refund_to_card(o["cardId"], o["amount"])
    o["status"] = "cancelled"
    product(o["productId"])["stock"] += o["qty"]
    store.save()
    return o
