"""로그인 · 상품 · 판매자 입점 · 외부 상품 제안 · 담당자 API"""

import random
import secrets
import time
from urllib.parse import quote, urlparse

import httpx
from fastapi import APIRouter, Body

from ..db import CommitRoute
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from ..auth import AUTH, DB, REVIEWER, SELLER_MANAGER, CurrentUser, issue_nonce, now_ms, verify_login
from ..chain import group_count, id_hash, is_reviewer, is_seller_manager, onchain_group, onchain_seller
from ..config import ALLOWED_MALLS, CATEGORIES, settings
from ..errors import ApiError
from ..models import AgentLog, Product, Proposal, Seller

router = APIRouter(route_class=CommitRoute)

MIN_DEADLINE_SECONDS = 10 * 60  # 제안 마감은 최소 10분 뒤 (시연에서 바로 마감까지 보여 줄 수 있게)
MAX_DEADLINE_SECONDS = 30 * 86_400  # 최대 30일 뒤
TINTS = ["#EEF2F7", "#F1E8DC", "#E7EEE6", "#F2F4EE", "#EEF5F3", "#F4F1EC", "#F3ECE4", "#EDEBE3"]


def validate(model, raw: dict):
    """권한 확인 뒤에 입력값을 검증할 때 쓴다 (검증 실패는 400)"""
    try:
        return model.model_validate(raw)
    except ValidationError as e:
        msgs = []
        for x in e.errors():
            loc = ".".join(str(i) for i in x["loc"])
            msg = x["msg"].removeprefix("Value error, ")
            msgs.append(f"{loc}: {msg}" if loc else msg)
        raise ApiError(400, ", ".join(msgs))


def short_id() -> str:
    return secrets.token_hex(6)


# ─────────────── 공통 ───────────────


@router.get("/health", summary="서버 상태 확인")
def health():
    """서버가 살아 있으면 {ok: true}"""
    return {"ok": True}


class NonceIn(BaseModel):
    address: str = Field(default="", description="로그인할 지갑 주소")


@router.post("/auth/nonce", summary="로그인용 nonce 발급")
def auth_nonce(body: NonceIn, db: Session = DB):
    """지갑으로 서명할 일회용 메시지를 만든다. 받은 message를 MetaMask로 서명해 /auth/verify로 보낸다"""
    return issue_nonce(db, body.address)


class VerifyIn(BaseModel):
    address: str = Field(description="로그인할 지갑 주소")
    signature: str = Field(pattern=r"^0x[0-9a-fA-F]+$", description="nonce 메시지에 대한 지갑 서명")


@router.post("/auth/verify", summary="서명 검증 후 토큰 발급")
def auth_verify(body: VerifyIn, db: Session = DB):
    """nonce 메시지 서명이 그 지갑의 것인지 확인하고 Bearer 토큰을 준다. 응답에 공구 담당자·입점 담당자 여부가 포함된다"""
    return verify_login(db, body.address, body.signature)


@router.get("/auth/me", summary="내 로그인 정보")
def auth_me(user: CurrentUser = AUTH):
    """저장해 둔 토큰이 아직 유효한지 확인 (만료 감지)"""
    return {
        "address": user.address,
        "expiresAt": user.expires_at,
        "isReviewer": is_reviewer(user.address),
        "isSellerManager": is_seller_manager(user.address),
    }


# ─────────────── 상품 ───────────────


def mall_page_url(p: Product) -> str | None:
    """외부 상품의 상품명·가격은 데모 쇼핑몰(mock)이 정하므로, 같은 상품을 보여 주는 데모 쇼핑몰 화면 주소"""
    if p.kind != "external" or not p.url:
        return None
    return f"{settings().mock_url}/shop/view?url={quote(p.url, safe='')}"


def product_out(p: Product, seller_name: str | None = None) -> dict:
    return {
        "id": p.id,
        "productHash": id_hash(p.id),
        "kind": p.kind,
        "seller": p.seller_id,
        "sellerName": seller_name,
        "name": p.name,
        "category": p.category,
        "option": p.option,
        "originalPrice": p.original_price,
        "price": p.price,
        "description": p.description,
        "url": p.url,
        "mallPageUrl": mall_page_url(p),
        "tint": p.tint,
    }


@router.get("/products", summary="상품 목록")
def products(db: Session = DB):
    """입점 상품과 외부 상품을 최신 순으로 돌려준다. 로그인 없이 볼 수 있다"""
    rows = db.execute(
        select(Product, Seller.name).outerjoin(Seller, Seller.id == Product.seller_id).order_by(Product.created_at.desc())
    ).all()
    return [product_out(p, name) for p, name in rows]


# ─────────────── 판매자 (SEL) ───────────────


def seller_out(s: Seller) -> dict:
    return {
        "id": s.id,
        "sellerIdHash": id_hash(s.id),
        "address": s.address,
        "name": s.name,
        "bizNo": s.biz_no,
        "contact": s.contact,
        "status": s.status,
        "rejectReason": s.reject_reason,
        "createdAt": s.created_at,
    }


class SellerIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, description="상호")
    bizNo: str = Field(pattern=r"^\d{3}-\d{2}-\d{5}$", description="사업자등록번호 (000-00-00000)")
    contact: str = Field(min_length=5, max_length=80, description="연락처 (전화번호 또는 이메일)")

    @field_validator("name", "bizNo", "contact", mode="before")
    @classmethod
    def strip(cls, v):
        return v.strip() if isinstance(v, str) else v


@router.post("/sellers", summary="판매자 입점 신청", status_code=201)
def seller_apply(body: SellerIn, user: CurrentUser = AUTH, db: Session = DB):
    """로그인한 지갑으로 입점을 신청한다. 반려·취소·해지된 신청은 다시 낼 수 있다. 승인은 입점 담당자가 한다"""
    exists = db.scalar(select(Seller).where(Seller.address == user.address))
    if exists and exists.status not in ("rejected", "cancelled"):
        raise ApiError(409, "이미 신청한 지갑이에요.")
    if exists:
        # 같은 판매자 번호를 다시 쓴다 (예전에 등록한 상품이 이 판매자를 가리키고 있어서)
        exists.name, exists.biz_no, exists.contact = body.name, body.bizNo, body.contact
        exists.status, exists.reject_reason, exists.created_at = "pending", None, now_ms()
        return seller_out(exists)
    s = Seller(id=f"seller:{short_id()}", address=user.address, name=body.name, biz_no=body.bizNo, contact=body.contact, status="pending", created_at=now_ms())
    db.add(s)
    db.flush()
    return seller_out(s)


@router.post("/sellers/me/cancel", summary="입점 신청 취소·입점 해지 요청")
def seller_cancel(user: CurrentUser = AUTH, db: Session = DB):
    """심사 중이면 바로 취소된다. 체인 등록부에 판매자로 올라가 있으면(승인됨) 해지 요청 상태가 되고,
    입점 담당자가 체인에서 판매자를 정지해야 해지가 끝난다. 이미 열린 공구는 결제 대상이 고정돼 그대로 진행된다"""
    s = db.scalar(select(Seller).where(Seller.address == user.address))
    if not s or s.status not in ("pending", "approved"):
        raise ApiError(409, "취소할 수 있는 입점 신청이 없어요.")
    registered_on_chain = onchain_seller(s.id)["active"]
    s.status = "leaving" if registered_on_chain else "cancelled"
    return seller_out(s)


@router.get("/sellers/me", summary="내 입점 신청 상태")
def seller_me(user: CurrentUser = AUTH, db: Session = DB):
    """신청 내역이 없으면 null"""
    s = db.scalar(select(Seller).where(Seller.address == user.address))
    return seller_out(s) if s else None


def approved_seller(db: Session, address: str) -> Seller:
    s = db.scalar(select(Seller).where(Seller.address == address))
    if not s or s.status != "approved":
        raise ApiError(403, "승인된 판매자만 할 수 있어요.")
    return s


class ProductIn(BaseModel):
    name: str = Field(min_length=2, max_length=60, description="상품명")
    category: str = Field(description="카테고리 (config.CATEGORIES 중 하나)")
    option: str = Field(min_length=1, max_length=40, description="옵션 (예: 200g, 블랙)")
    originalPrice: int = Field(gt=0, description="정가 (원)")
    price: int = Field(gt=0, description="공구가 (원, 정가 이하)")
    description: str = Field(default="", max_length=1000, description="상품 설명")

    @field_validator("category")
    @classmethod
    def valid_category(cls, v):
        if v not in CATEGORIES:
            raise ValueError("카테고리가 올바르지 않아요")
        return v

    @model_validator(mode="after")
    def price_le_original(self):
        if self.price > self.originalPrice:
            raise ValueError("공구가는 정가보다 클 수 없어요.")
        return self


@router.post("/products", summary="상품 등록", status_code=201)
def product_create(raw: dict = Body(...), user: CurrentUser = AUTH, db: Session = DB):
    """승인된 판매자만 등록할 수 있다. 공구가는 정가 이하여야 한다"""
    seller = approved_seller(db, user.address)
    body = validate(ProductIn, raw)
    p = Product(
        id=f"product:{short_id()}",
        kind="listed",
        seller_id=seller.id,
        name=body.name.strip(),
        category=body.category,
        option=body.option.strip(),
        original_price=body.originalPrice,
        price=body.price,
        description=body.description.strip(),
        tint=random.choice(TINTS),
        created_at=now_ms(),
    )
    db.add(p)
    db.flush()
    return product_out(p, seller.name)


@router.get("/products/mine", summary="내가 등록한 상품")
def products_mine(user: CurrentUser = AUTH, db: Session = DB):
    """승인된 판매자 전용"""
    seller = approved_seller(db, user.address)
    rows = db.scalars(select(Product).where(Product.seller_id == seller.id).order_by(Product.created_at.desc())).all()
    return [product_out(p, seller.name) for p in rows]


# ─────────────── 외부 상품 제안 (GB-02, LNK-01·02) ───────────────


def check_mall_url(raw: str) -> tuple[str, str]:
    try:
        u = urlparse(raw)
    except ValueError:
        raise ApiError(400, "링크 형식이 올바르지 않아요.")
    if not u.scheme or not u.hostname:
        raise ApiError(400, "링크 형식이 올바르지 않아요.")
    if u.scheme != "https":
        raise ApiError(400, "https 링크만 받아요.")
    host = u.hostname.removeprefix("www.")
    mall = next((d for d in ALLOWED_MALLS if host == d or host.endswith("." + d)), None)
    if not mall:
        raise ApiError(400, "허용된 쇼핑몰 링크가 아니에요. (쿠팡, 네이버 스마트스토어, 11번가, 도매꾹)")
    return raw, ALLOWED_MALLS[mall]


def mall_quote(url: str) -> dict:
    """쇼핑몰(mock)에서 상품명·옵션·지금 가격을 받아 온다. 이 값들은 제안자가 아니라 쇼핑몰이 정한다.
    Render 무료 플랜의 mock은 쉬고 있으면 깨어나는 데 1분 가까이 걸려서 넉넉히 기다린다"""
    try:
        res = httpx.get(f"{settings().mock_url}/shop/api/quote", params={"url": url}, timeout=70)
        res.raise_for_status()
        return res.json()
    except (httpx.HTTPError, ValueError):
        raise ApiError(502, "쇼핑몰에서 가격을 불러오지 못했어요. 잠시 후 다시 시도해 주세요.")


class PreviewIn(BaseModel):
    url: str = Field(description="상품 링크")


@router.post("/proposals/preview", summary="제안할 상품의 현재 가격 조회")
def proposal_preview(body: PreviewIn, _: CurrentUser = AUTH):
    """링크를 확인하고 쇼핑몰의 상품명·카테고리·옵션·지금 가격·재고를 돌려준다 (제안 화면이 자동으로 채운다)"""
    url, _merchant = check_mall_url(body.url)
    q = mall_quote(url)
    return {"name": q["name"], "category": q["category"], "options": q["options"], "price": q["price"], "inStock": q["inStock"]}


class ProposalIn(BaseModel):
    url: str = Field(description="상품 링크 (쿠팡·네이버 스마트스토어·11번가 https)")
    name: str = Field(default="", max_length=60, description="무시됨 — 서버가 쇼핑몰에서 직접 읽는다 (예전 클라이언트 호환용)")
    category: str = Field(description="카테고리 (config.CATEGORIES 중 하나)")
    option: str = Field(min_length=1, max_length=40, description="옵션 (쇼핑몰 옵션 중 하나)")
    currentPrice: int = Field(default=0, ge=0, description="무시됨 — 서버가 쇼핑몰에서 직접 읽는다 (예전 클라이언트 호환용)")
    maxPrice: int = Field(gt=0, description="이 가격을 넘으면 결제하지 않는 상한 (원)")
    minParticipants: int = Field(ge=2, le=1000, description="최소 참여 인원 (마감 때 이만큼 모이면 성사)")
    maxPerUser: int = Field(ge=1, le=100, description="1인 최대 수량")
    deadline: int = Field(description="마감 시각 (unix 초)")
    reason: str = Field(default="", max_length=300, description="제안 이유")

    @field_validator("category")
    @classmethod
    def valid_category(cls, v):
        if v not in CATEGORIES:
            raise ValueError("카테고리가 올바르지 않아요")
        return v

    @field_validator("deadline")
    @classmethod
    def valid_deadline(cls, v):
        now = time.time()
        # 담당자가 검토하고 체인에 공구를 열 시간이 필요하므로 최소 10분 뒤
        if v < now + MIN_DEADLINE_SECONDS:
            raise ValueError("마감은 지금부터 10분 이후로 골라 주세요")
        if v > now + MAX_DEADLINE_SECONDS:
            raise ValueError("마감은 30일 안으로 골라 주세요")
        return v


def proposal_out(pr: Proposal, p: Product) -> dict:
    return {
        "id": pr.id,
        "proposer": pr.proposer,
        "productId": pr.product_id,
        "productHash": id_hash(pr.product_id),
        "merchantId": pr.merchant_id,
        "merchantIdHash": id_hash(pr.merchant_id),
        "name": p.name,
        "category": p.category,
        "option": p.option,
        "url": p.url,
        "currentPrice": p.original_price,
        "maxPrice": pr.max_price,
        "minParticipants": pr.min_participants,
        "maxPerUser": pr.max_per_user,
        "deadline": pr.deadline,
        "reason": pr.reason,
        "status": pr.status,
        "rejectReason": pr.reject_reason,
        "groupId": pr.group_id,
        "createdAt": pr.created_at,
    }


def proposals_query():
    return select(Proposal, Product).join(Product, Product.id == Proposal.product_id)


@router.post("/proposals", summary="외부 상품 공구 제안", status_code=201)
def proposal_create(body: ProposalIn, user: CurrentUser = AUTH, db: Session = DB):
    """쿠팡·네이버 스마트스토어·11번가 https 링크만 받는다. 공구 담당자가 검토 후 체인에 공구를 연다"""
    url, merchant_id = check_mall_url(body.url)
    quote = mall_quote(url)
    current_price = quote["price"]
    option = body.option.strip()
    if option not in quote["options"]:
        raise ApiError(400, f"쇼핑몰에 없는 옵션이에요. ({', '.join(quote['options'])} 중에서 골라 주세요)")
    if body.maxPrice < current_price:
        raise ApiError(400, f"최대 가격은 지금 쇼핑몰 가격({current_price:,}원) 이상이어야 해요.")
    now = now_ms()
    p = Product(
        id=f"product:{short_id()}",
        kind="external",
        name=quote["name"],
        category=body.category,
        option=option,
        original_price=current_price,
        price=body.maxPrice,
        description=body.reason.strip(),
        url=url,
        tint=random.choice(TINTS),
        created_at=now,
    )
    pr = Proposal(
        id=f"prop_{short_id()}",
        proposer=user.address,
        product_id=p.id,
        merchant_id=merchant_id,
        max_price=body.maxPrice,
        min_participants=body.minParticipants,
        max_per_user=body.maxPerUser,
        deadline=body.deadline,
        reason=body.reason.strip(),
        status="pending",
        created_at=now,
    )
    db.add_all([p, pr])
    db.flush()
    return proposal_out(pr, p)


@router.get("/proposals/mine", summary="내 공구 제안 목록")
def proposals_mine(user: CurrentUser = AUTH, db: Session = DB):
    """내가 낸 제안과 검토 상태(대기·승인·반려)를 최신 순으로 돌려준다"""
    rows = db.execute(proposals_query().where(Proposal.proposer == user.address).order_by(Proposal.created_at.desc())).all()
    return [proposal_out(pr, p) for pr, p in rows]


# ─────────────── 담당자 (ADM) ───────────────
# 체인 기록(판매자 등록, 외부 공구 생성)은 담당자가 자기 지갑으로 직접 보내고,
# 서버는 체인을 읽어 실제로 기록됐는지 확인한 뒤에만 상태를 바꾼다.


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=200, description="반려 사유")


@router.get("/admin/sellers", summary="입점 신청 목록 (입점 담당자)")
def admin_sellers(_: CurrentUser = SELLER_MANAGER, db: Session = DB):
    """처리할 일(승인 대기·해지 요청)이 먼저 나온다"""
    needs_action = Seller.status.in_(["pending", "leaving"])
    rows = db.scalars(select(Seller).order_by(case((needs_action, 0), else_=1), Seller.created_at.desc())).all()
    return [seller_out(s) for s in rows]


@router.post("/admin/sellers/{seller_id}/approve", summary="입점 승인 (입점 담당자)")
def admin_seller_approve(seller_id: str, _: CurrentUser = SELLER_MANAGER, db: Session = DB):
    """입점 담당자가 자기 지갑으로 setSeller 트랜잭션을 먼저 보내야 한다. 서버는 체인에 등록됐는지 확인한 뒤에만 승인 처리한다"""
    s = db.get(Seller, seller_id)
    if not s:
        raise ApiError(404, "신청을 찾을 수 없어요.")
    chain = onchain_seller(s.id)
    if not chain["active"] or chain["wallet"].lower() != s.address.lower():
        raise ApiError(409, "컨트랙트에 판매자 지갑이 아직 등록되지 않았어요. setSeller 트랜잭션을 먼저 보내 주세요.")
    s.status, s.reject_reason = "approved", None
    return seller_out(s)


@router.post("/admin/sellers/{seller_id}/close", summary="입점 해지 완료 (입점 담당자)")
def admin_seller_close(seller_id: str, _: CurrentUser = SELLER_MANAGER, db: Session = DB):
    """해지 요청한 판매자를 입점 담당자가 setSeller(…, false)로 체인에서 정지한 뒤 호출한다. 서버는 체인을 확인한다"""
    s = db.get(Seller, seller_id)
    if not s or s.status != "leaving":
        raise ApiError(404, "해지 요청한 판매자가 아니에요.")
    if onchain_seller(s.id)["active"]:
        raise ApiError(409, "컨트랙트에서 판매자가 아직 정지되지 않았어요. setSeller(…, false) 트랜잭션을 먼저 보내 주세요.")
    s.status = "cancelled"
    return seller_out(s)


@router.post("/admin/sellers/{seller_id}/reject", summary="입점 반려 (입점 담당자)")
def admin_seller_reject(seller_id: str, body: ReasonIn, _: CurrentUser = SELLER_MANAGER, db: Session = DB):
    """대기 중인 신청만 반려할 수 있다"""
    s = db.get(Seller, seller_id)
    if not s or s.status != "pending":
        raise ApiError(404, "대기 중인 신청이 아니에요.")
    s.status, s.reject_reason = "rejected", body.reason.strip()
    return {"ok": True}


@router.get("/admin/proposals", summary="공구 제안 목록 (공구 담당자)")
def admin_proposals(_: CurrentUser = REVIEWER, db: Session = DB):
    """대기 중인 제안이 먼저 나온다"""
    rows = db.execute(proposals_query().order_by(case((Proposal.status == "pending", 0), else_=1), Proposal.created_at.desc())).all()
    return [proposal_out(pr, p) for pr, p in rows]


RECENT_GROUPS_TO_SCAN = 30  # 중복 확인은 최근 공구만 본다 (체인 조회 횟수 제한)


def matches_proposal(g: dict | None, pr: Proposal) -> bool:
    """체인 공구가 이 제안(외부 상품·같은 상품·같은 쇼핑몰·등록자=제안자)으로 만든 것인지"""
    return (
        g is not None
        and g["kind"] == 1
        and g["productHash"] == id_hash(pr.product_id)
        and g["partyId"] == id_hash(pr.merchant_id)
        and g["creator"].lower() == pr.proposer.lower()
    )


@router.get("/admin/proposals/{proposal_id}/existing-group", summary="제안으로 이미 만든 체인 공구 찾기 (공구 담당자)")
def admin_proposal_existing_group(proposal_id: str, _: CurrentUser = REVIEWER, db: Session = DB):
    """승인 버튼이 두 번 눌리거나 서버 기록 전에 실패하면, 체인에는 공구가 이미 있다.
    새로 만들지 않고 그 공구로 승인하도록, 최근 공구 중 이 제안과 맞는 것을 돌려준다 (없으면 null)"""
    pr = db.get(Proposal, proposal_id)
    if not pr:
        raise ApiError(404, "제안을 찾을 수 없어요.")
    # 다른 제안이 이미 쓰고 있는 공구는 건너뛴다 (같은 사람이 같은 상품을 두 번 제안한 경우)
    used_group_ids = set(db.scalars(select(Proposal.group_id).where(Proposal.group_id.is_not(None))))
    count = group_count()
    for group_id in range(count, max(0, count - RECENT_GROUPS_TO_SCAN), -1):
        if group_id in used_group_ids:
            continue
        if matches_proposal(onchain_group(group_id), pr):
            return {"groupId": group_id}
    return {"groupId": None}


class ApproveProposalIn(BaseModel):
    groupId: int = Field(gt=0, description="createExternalGroup으로 체인에 만든 공구 번호")


@router.post("/admin/proposals/{proposal_id}/approve", summary="공구 제안 승인 (공구 담당자)")
def admin_proposal_approve(proposal_id: str, body: ApproveProposalIn, _: CurrentUser = REVIEWER, db: Session = DB):
    """공구 담당자가 createExternalGroup 트랜잭션을 먼저 보내야 한다. 체인의 공구가 제안 내용(상품·쇼핑몰·제안자)과 같을 때만 승인된다"""
    row = db.execute(proposals_query().where(Proposal.id == proposal_id)).first()
    if not row or row[0].status != "pending":
        raise ApiError(404, "대기 중인 제안이 아니에요.")
    pr, p = row
    if not matches_proposal(onchain_group(body.groupId), pr):
        raise ApiError(409, "체인의 공구가 이 제안과 맞지 않아요. createExternalGroup 을 먼저 보내 주세요.")
    pr.status, pr.group_id = "approved", body.groupId
    return proposal_out(pr, p)


@router.post("/admin/proposals/{proposal_id}/reject", summary="공구 제안 반려 (공구 담당자)")
def admin_proposal_reject(proposal_id: str, body: ReasonIn, _: CurrentUser = REVIEWER, db: Session = DB):
    """대기 중인 제안만 반려할 수 있다"""
    pr = db.get(Proposal, proposal_id)
    if not pr or pr.status != "pending":
        raise ApiError(404, "대기 중인 제안이 아니에요.")
    pr.status, pr.reject_reason = "rejected", body.reason.strip()
    return {"ok": True}


# ─────────────── 진행 기록 (에이전트 활동) ───────────────


@router.get("/groups/{group_id}/activity", summary="공구 진행 기록")
def group_activity(group_id: int, db: Session = DB):
    """에이전트가 이 공구에 한 일 (상품 확인 결과·결제·주문·배송·수수료). 최신 순"""
    import json as _json

    rows = db.scalars(select(AgentLog).where(AgentLog.group_id == group_id).order_by(AgentLog.id.desc()).limit(50)).all()
    return [
        {"action": r.action, "message": r.message, "detail": _json.loads(r.detail) if r.detail else None, "txHash": r.tx_hash, "createdAt": r.created_at}
        for r in rows
    ]
