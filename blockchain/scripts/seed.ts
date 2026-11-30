import { ethers, network } from "hardhat";
import { time } from "@nomicfoundation/hardhat-network-helpers";
import fs from "fs";
import path from "path";

/**
 * 로컬 데모 데이터: frontend/src/lib/catalog.json 의 상품으로 공구를 만들고 참여자를 채운다.
 * 사용: npm run node → npm run deploy:local → npm run seed:local
 */
async function main() {
  if (network.name !== "localhost" && network.name !== "hardhat") throw new Error("로컬 네트워크 전용");

  const dep = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "deployments", `${network.name}.json`), "utf8"));
  const catalog = JSON.parse(
    fs.readFileSync(path.join(__dirname, "..", "..", "frontend", "src", "lib", "catalog.json"), "utf8")
  );
  const signers = await ethers.getSigners();
  const [, , agent, , seller] = signers;
  const buyers = signers.slice(8, 19); // #19는 입점 담당자
  const reviewer = signers[1];

  const token = await ethers.getContractAt("ChainBuyUSD", dep.ChainBuyUSD);
  const cb = await ethers.getContractAt("ChainBuy", dep.ChainBuy);
  const won = (n: number) => ethers.parseUnits(String(n), 6);

  // 모든 로컬 계정에 테스트 토큰 지급 (MetaMask로 hardhat 계정을 가져와 쓰는 경우 대비)
  for (const s of signers) {
    await (await token.mint(s.address, won(10_000_000))).wait();
    await (await token.connect(s).approve(dep.ChainBuy, ethers.MaxUint256)).wait();
  }

  const now = await time.latest();
  // min: 최소 참여 인원, people: 참여시킬 사람 수 (buyers 11명 이내), hours: 마감까지 남은 시간
  // done: 결제·배송까지 진행해 둘 공구 (마감을 20초 뒤로 잡고 체인 시간을 그만큼만 넘긴다)
  const plan = [
    { min: 10, people: 8, hours: 50 },
    { min: 8, people: 7, hours: 10 },
    { min: 6, people: 3, hours: 70 },
    { min: 5, people: 6, hours: 20 },
    { min: 10, people: 4, hours: 90 },
    { min: 6, people: 2, hours: 30 },
    { min: 12, people: 11, hours: 60 },
    { min: 5, people: 6, hours: 0, done: true },
    { min: 8, people: 4, hours: 80 },
    { min: 10, people: 9, hours: 15 },
    { min: 6, people: 5, hours: 45 },
    { min: 8, people: 2, hours: 100 },
    { min: 5, people: 5, hours: 22 },
    { min: 10, people: 6, hours: 65 },
    { min: 8, people: 7, hours: 35 },
    { min: 12, people: 3, hours: 120 },
  ];

  for (let i = 0; i < catalog.products.length && i < plan.length; i++) {
    const p = catalog.products[i];
    const c = plan[i];
    const deadline = c.done ? (await time.latest()) + 20 : now + c.hours * 3600;
    await (
      await cb.connect(seller).createListedGroup(ethers.id(p.seller), {
        productHash: ethers.id(p.id),
        maxPrice: won(p.price),
        minParticipants: c.min,
        maxPerUser: 3,
        deadline,
      })
    ).wait();
    const id = await cb.groupCount();

    for (let b = 0; b < c.people; b++) {
      const qty = 1 + ((b + i) % 3); // 1인 최대 3개
      await (await cb.connect(buyers[b]).deposit(id, qty, ethers.id(`addr:${buyers[b].address}`))).wait();
    }

    if (c.done) {
      if ((await time.latest()) < deadline) await time.increaseTo(deadline);
      await (await cb.finalize(id)).wait();
      await (await cb.connect(agent).submitCheck(id, won(Math.round(p.price * 0.95)), ethers.id("check"))).wait();
      await (await cb.connect(reviewer).approve(id)).wait();
      await (await cb.connect(agent).payListed(id)).wait();
      await (await cb.connect(agent).submitOrderProof(id, ethers.id(`order:${id}`))).wait();
      await (await cb.connect(agent).markShipped(id)).wait();
    }
    console.log(`#${id} ${p.name} ${c.people}/${c.min}명`);
  }
}

main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
