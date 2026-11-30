"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, Proposal, Seller } from "@/lib/api";
import { CATEGORIES } from "@/lib/categories";
import { useAuth } from "@/components/AuthProvider";
import { LoginGate } from "@/components/LoginGate";
import { Field, Notice } from "@/components/Field";
import { deadlineFromInput, defaultDeadlineInput, earliestDeadlineInput } from "@/lib/createdGroup";

const ALLOWED = ["coupang.com", "smartstore.naver.com", "11st.co.kr", "domeggook.com"];

/** 최대 가격 기본값: 현재 가격 +10%, 100원 단위로 올림 */
function defaultMaxPrice(currentPrice: number) {
  return Math.ceil((currentPrice * 1.1) / 100) * 100;
}

type Quote = { name: string; category: string; options: string[]; price: number; inStock: boolean };

/** 이 시간이 지나도 답이 없으면 "쇼핑몰 서버가 깨어나는 중" 안내를 보여 준다 */
const SLOW_QUOTE_MS = 3000;

type Mode = "seller" | "proposal";

/**
 * 공동구매 열기 — 위의 두 카드로 언제든 방식을 바꿀 수 있다
 * - 판매자: 판매자센터에서 내 상품을 등록하고 공구를 연다 (입점 전이면 입점 신청으로 안내)
 * - 일반 사용자: 대형 쇼핑몰 상품을 링크로 제안 → 담당자 확인 후 공구가 열린다
 */
export default function CreatePage() {
  const [mode, setMode] = useState<Mode>("proposal");

  return (
    <div className="mx-auto flex max-w-[880px] flex-col gap-8 px-4 py-10 md:px-6">
      <div>
        <h1 className="text-[28px] font-extrabold tracking-tight">공동구매 열기</h1>
        <p className="mt-2 text-[15px] text-muted">조건은 공구가 열릴 때 체인에 기록되고, 이후에는 누구도 바꿀 수 없어요.</p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2" role="group" aria-label="공구 여는 방식">
        <ModeCard
          selected={mode === "seller"}
          onSelect={() => setMode("seller")}
          kicker="판매자"
          title="내 상품으로 공구 열기"
          description="판매자센터에서 상품 등록·공구 열기 · 결제 즉시 정산"
        />
        <ModeCard
          selected={mode === "proposal"}
          onSelect={() => setMode("proposal")}
          kicker="일반 사용자"
          title="대형 쇼핑몰 상품 제안"
          description="써 보고 좋았던 상품을 링크로 제안 · 담당자 확인 후 열림"
        />
      </div>

      {mode === "seller" ? (
        <LoginGate what="내 상품으로 공구 열기">
          <SellerGuide />
        </LoginGate>
      ) : (
        <LoginGate what="공구 제안">
          <ProposalForm />
        </LoginGate>
      )}
    </div>
  );
}

function ModeCard(props: { selected: boolean; onSelect: () => void; kicker: string; title: string; description: string }) {
  const style = props.selected ? "border-accent bg-accent-tint" : "border-line hover:border-ink";
  return (
    <button type="button" aria-pressed={props.selected} onClick={props.onSelect} className={`rounded-xl border-2 p-5 text-left ${style}`}>
      <span className="text-xs font-bold text-accent">{props.kicker}</span>
      <strong className="mt-1 block text-lg">{props.title}</strong>
      <span className="mt-1 block text-sm text-[#4A4A4A]">{props.description}</span>
    </button>
  );
}

/** 판매자 방식: 입점 상태에 따라 갈 곳을 알려 준다 (공구는 판매자센터에서 연다) */
function SellerGuide() {
  const { session } = useAuth();
  const token = session!.token;
  const me = useQuery({ queryKey: ["seller-me", token], queryFn: () => api<Seller | null>("/sellers/me", { token }) });

  if (me.isLoading) return <p className="text-muted">불러오는 중…</p>;
  if (me.error) return <Notice tone="error">{(me.error as Error).message}</Notice>;

  const seller = me.data;
  const isApproved = seller?.status === "approved";
  const isPending = seller?.status === "pending";

  return (
    <div className="flex flex-col gap-4 rounded-2xl border border-line p-6 md:p-8">
      {isApproved && (
        <>
          <p className="text-[15px]">
            <strong>{seller.name}</strong> 판매자로 입점돼 있어요. 판매자센터에서 상품을 등록하고, 최소 인원·마감 일시를 정해 공구를 열어요.
          </p>
          <Link href="/seller" className="btn-primary h-12 self-start px-6">
            판매자센터에서 공구 열기 →
          </Link>
        </>
      )}
      {isPending && (
        <>
          <p className="text-[15px]">입점 신청을 검토하고 있어요. 담당자가 승인하면 상품을 등록하고 공구를 열 수 있어요.</p>
          <Link href="/seller" className="btn-line h-12 self-start px-6">
            판매자센터에서 신청 상태 보기 →
          </Link>
        </>
      )}
      {!isApproved && !isPending && (
        <>
          <p className="text-[15px]">
            아직 입점한 판매자가 아니에요. 내 상품으로 공구를 열려면 먼저 판매자 입점을 신청해 주세요.
            {seller?.status === "rejected" && ` (이전 신청 반려: ${seller.rejectReason ?? "사유 없음"})`}
          </p>
          <Link href="/seller" className="btn-primary h-12 self-start px-6">
            판매자 입점하러 가기 →
          </Link>
        </>
      )}
    </div>
  );
}

const empty = {
  url: "",
  name: "",
  category: CATEGORIES[0].name,
  option: "",
  currentPrice: 0,
  maxPrice: 0,
  minParticipants: 10,
  maxPerUser: 2,
  deadline: defaultDeadlineInput(5),
  reason: "",
};

function ProposalForm() {
  const { session } = useAuth();
  const [f, setF] = useState(empty);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<Proposal | null>(null);

  let host = "";
  try {
    host = f.url ? new URL(f.url).hostname.replace(/^www\./, "") : "";
  } catch {
    host = "";
  }
  const allowed = f.url.startsWith("https://") && ALLOWED.some((d) => host === d || host.endsWith(`.${d}`));

  // 상품명·옵션·현재 가격은 제안자가 쓰지 않고, 링크를 넣으면 쇼핑몰에서 읽어 온다
  const [quote, setQuote] = useState<Quote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [quoting, setQuoting] = useState(false);
  const [quoteSlow, setQuoteSlow] = useState(false);
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    setQuote(null);
    setQuoteError(null);
    setQuoting(false);
    setQuoteSlow(false);
    if (!allowed) return;
    let cancelled = false;
    let slowTimer: ReturnType<typeof setTimeout> | undefined;
    // 입력이 멈춘 뒤 0.5초 후에 한 번만 조회한다
    const timer = setTimeout(async () => {
      setQuoting(true);
      slowTimer = setTimeout(() => setQuoteSlow(true), SLOW_QUOTE_MS);
      try {
        const q = await api<Quote>("/proposals/preview", { token: session!.token, body: { url: f.url } });
        if (cancelled) return;
        setQuote(q);
        setF((prev) => ({
          ...prev,
          name: q.name,
          category: q.category,
          option: q.options[0] ?? "",
          currentPrice: q.price,
          maxPrice: defaultMaxPrice(q.price),
        }));
      } catch (err) {
        if (!cancelled) setQuoteError((err as Error).message);
      } finally {
        clearTimeout(slowTimer);
        if (!cancelled) {
          setQuoting(false);
          setQuoteSlow(false);
        }
      }
    }, 500);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      clearTimeout(slowTimer);
    };
  }, [f.url, allowed, session, retryCount]);

  const fromMall = (value: string) => (quoting ? "쇼핑몰에서 읽는 중…" : quote ? value : "링크를 넣으면 자동으로 채워져요");
  const currentPriceText = fromMall(quote ? `${quote.price.toLocaleString()}원` : "");
  const maxPriceTooLow = quote !== null && f.maxPrice < quote.price;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body = { ...f, deadline: Number(deadlineFromInput(f.deadline)) };
      setDone(await api<Proposal>("/proposals", { token: session!.token, body }));
      setF(empty);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (done)
    return (
      <Notice tone="ok">
        <strong>제안을 접수했어요.</strong> 담당자가 링크와 조건을 확인하면 공구가 열려요.{" "}
        <Link href="/my" className="font-bold underline">
          내 제안 보기
        </Link>
        <br />
        <button type="button" className="mt-2 text-sm font-bold underline" onClick={() => setDone(null)}>
          다른 상품 제안하기
        </button>
      </Notice>
    );

  return (
    <form onSubmit={submit} className="flex flex-col gap-6 rounded-2xl border border-line p-6 md:p-8">
      <Field label="상품 링크" hint={`허용 쇼핑몰: ${ALLOWED.join(", ")} · https 링크만, 단축 URL 불가`}>
        <input className="input" type="url" required placeholder="https://www.coupang.com/vp/products/..." value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} />
      </Field>
      {f.url && (
        <Notice tone={allowed ? "ok" : "error"}>
          {allowed ? `${host} — 허용된 쇼핑몰이에요` : "허용되지 않은 링크예요. 허용 쇼핑몰의 https 링크만 제안할 수 있어요."}
        </Notice>
      )}
      {quoteSlow && <Notice>쇼핑몰 서버가 쉬고 있었다면 깨어나는 데 1분쯤 걸려요. 잠시만 기다려 주세요.</Notice>}
      {quoteError && (
        <Notice tone="error">
          {quoteError}{" "}
          <button type="button" className="font-bold underline" onClick={() => setRetryCount((n) => n + 1)}>
            다시 시도
          </button>
        </Notice>
      )}
      {quote && !quote.inStock && <Notice tone="error">지금 이 상품은 품절이에요.</Notice>}

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="상품명" hint="쇼핑몰 상품명 · 수정 불가">
          <input className="input bg-[#F4F4F2] text-[#4A4A4A]" readOnly tabIndex={-1} value={fromMall(f.name)} />
        </Field>
        <Field label="카테고리">
          <select className="input" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
            {CATEGORIES.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
        </Field>
        <Field label="옵션" hint="쇼핑몰 옵션 중에서 골라요 · 담당자·AI가 이 옵션으로 결제해요">
          <select className="input" required disabled={!quote} value={f.option} onChange={(e) => setF({ ...f, option: e.target.value })}>
            {!quote && <option value="">{fromMall("")}</option>}
            {quote?.options.map((option) => (
              <option key={option}>{option}</option>
            ))}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="현재 가격" hint="쇼핑몰 가격 · 수정 불가">
            <input className="input bg-[#F4F4F2] text-[#4A4A4A]" readOnly tabIndex={-1} value={currentPriceText} />
          </Field>
          <Field label="최대 가격 (원)" hint={maxPriceTooLow ? "현재 가격 이상으로 정해 주세요" : "이보다 오르면 전액 환불"}>
            <input className="input" type="number" min={1} required value={f.maxPrice || ""} onChange={(e) => setF({ ...f, maxPrice: Number(e.target.value) })} />
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Field label="최소 인원 (명)" hint="마감 때 이만큼 모이면 성사">
            <input className="input" type="number" min={2} required value={f.minParticipants || ""} onChange={(e) => setF({ ...f, minParticipants: Number(e.target.value) })} />
          </Field>
          <Field label="1인 최대 (개)">
            <input className="input" type="number" min={1} required value={f.maxPerUser || ""} onChange={(e) => setF({ ...f, maxPerUser: Number(e.target.value) })} />
          </Field>
        </div>
        <Field label="마감 일시" hint="이때 최소 인원이 안 되면 전액 환불">
          <input className="input" type="datetime-local" required min={earliestDeadlineInput(10)} value={f.deadline} onChange={(e) => setF({ ...f, deadline: e.target.value })} />
        </Field>
      </div>
      <Field label="추천 이유 (선택)">
        <textarea className="input h-24 py-3" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} placeholder="써 보니 좋았던 점을 적어 주세요" />
      </Field>

      <Notice>
        • 결제는 그 쇼핑몰에서만 쓸 수 있는 일회용 카드로 이루어져요. 제안한 사람에게 돈이 가지 않아요.
        <br />• 이용료 5%가 예치금에 포함되고, 상품 화면에 표시돼요.
      </Notice>
      {error && <Notice tone="error">{error}</Notice>}
      <button type="submit" className="btn-primary h-[52px] text-base" disabled={busy || !allowed || !quote || maxPriceTooLow}>
        {busy ? "제안하는 중…" : "공구 제안하기"}
      </button>
    </form>
  );
}
