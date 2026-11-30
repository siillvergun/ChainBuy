import { parseEventLogs, type TransactionReceipt } from "viem";
import { chainBuyAbi } from "./contracts.generated";

/** 공구 생성 트랜잭션 영수증에서 새 공구 id를 꺼낸다 (groupCount를 다시 읽는 것보다 정확) */
export function createdGroupId(receipt: TransactionReceipt): bigint | null {
  const logs = parseEventLogs({ abi: chainBuyAbi, logs: receipt.logs, eventName: "GroupCreated" });
  return logs[0]?.args.id ?? null;
}

/** Date → <input type="datetime-local"> 값 (내 컴퓨터 시간대 기준 "YYYY-MM-DDTHH:mm") */
export function toDateTimeInput(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** 마감 입력칸 기본값: 지금부터 days일 뒤, 정각으로 맞춤 */
export function defaultDeadlineInput(days: number): string {
  const date = new Date(Date.now() + days * 86_400_000);
  date.setMinutes(0, 0, 0);
  return toDateTimeInput(date);
}

/** 지금부터 minutes분 뒤 (마감 입력칸의 min 값) */
export const earliestDeadlineInput = (minutes: number) => toDateTimeInput(new Date(Date.now() + minutes * 60_000));

/** datetime-local 값 → 컨트랙트에 넣을 마감 시각 (unix 초) */
export const deadlineFromInput = (value: string) => BigInt(Math.floor(new Date(value).getTime() / 1000));
