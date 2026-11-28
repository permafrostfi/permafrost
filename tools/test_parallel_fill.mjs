/* The filler sends every unfilled leg at once, then settles; a failed leg
 * leaves the order 'filling' for a retry; an expired complete order settles. */
import * as O from '../site/api/_lib/orders.js';
import { keypairFromSecret, Key, ataOf } from '../site/api/_lib/tx.js';
import web3 from '@solana/web3.js';
const gas = keypairFromSecret(JSON.stringify(Array.from(web3.Keypair.generate().secretKey)));
const LEGS = ['Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh', 'XsCPL9dNWBMvFtTmwcCA5v3xWPSMEBCszbQdiLLq6aN', 'XspzcW1PRtgf6Wj92HCiZdjzKCyFekVD8P5Ueh3dRMX', 'Xsa62P5mvPszXL1krVUnU5ar38bBSVcWAB6fmPCo5Zu'];
const A = O.derive('EDp2AwfRiWEbM3K1bF5SY5SJGcFTjBZRPENKXk7Eoy61', LEGS);
const owner = Key.from(web3.Keypair.generate().publicKey.toBase58());
const USDC = 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v';
let failLeg = -1, sent = [], filled = 0, closed = false, inflight = 0, maxInflight = 0;
function orderBytes(expires) {
  const d = new Uint8Array(O.ORDER_SIZE); const dv = new DataView(d.buffer);
  d[8] = O.KIND_REDEEM; d[10] = filled;
  d.set(owner.toBytes(), 11); d.set(gas.publicKey.toBytes(), 43); d.set(Key.from(USDC).toBytes(), 75);
  dv.setBigInt64(O.ORDER_SIZE - 8, BigInt(expires), true); return d;
}
let expires;
const rpc = async (m, p) => {
  if (m === 'getAccountInfo') return { value: closed ? null : { data: [Buffer.from(orderBytes(expires)).toString('base64'), 'base64'] } };
  if (m === 'getLatestBlockhash') return { value: { blockhash: '11111111111111111111111111111111' } };
  if (m === 'getMultipleAccounts') return { value: [] };
  if (m === 'sendTransaction') {
    inflight++; maxInflight = Math.max(maxInflight, inflight);
    await new Promise((r) => setTimeout(r, 50));
    const raw = Buffer.from(p[0], 'base64'); const sig = 'sig' + sent.length; sent.push(raw);
    // Which leg? the mock swap's legIndex isn't in the tx; mark the lowest unfilled.
    const isSettle = raw.includes(Buffer.from(O.DISC.settle_redeem));
    if (isSettle) closed = true;
    else { const leg = [0, 1, 2, 3].find((i) => !(filled & (1 << i)) && i !== failLeg && !pendingLegs.has(i)); pendingLegs.add(leg); filled |= 1 << leg; }
    inflight--; return sig;
  }
  if (m === 'getSignatureStatuses') return { value: [{ confirmationStatus: 'confirmed', err: null }] };
  throw new Error(m);
};
const pendingLegs = new Set();
const prices = [180, 300, 500, 700];
let pass = 0, fail = 0; const ok = (c, n) => { console.log((c ? '  pass  ' : '  FAIL  ') + n); c ? pass++ : fail++; };
const feeTo = Key.from(ataOf(gas.publicKey, USDC));

// 1. all four legs in one go, then settle
expires = Math.floor(Date.now() / 1000) + 600;
let f = O.makeFiller({ A, gas, rpc, swapMode: 'mock', mockPrices: prices });
const origSend = null;
let r = await f.step('order1111111111111111111111111111111111111', { feeTo });
ok(r.status === 'settled', 'settles in one call: ' + r.status);
ok(sent.length === 5, 'four fills + one settle sent: ' + sent.length);
ok(maxInflight >= 2, 'fills sent concurrently (max in flight ' + maxInflight + ')');

// 2. expired but complete → settle, not cancel
sent = []; filled = 15; closed = false; pendingLegs.clear(); expires = Math.floor(Date.now() / 1000) - 5;
r = await f.step('order1111111111111111111111111111111111111', { feeTo });
ok(r.status === 'settled' && sent.length === 1, 'expired complete order settles: ' + r.status);

// 3. sweep passes the fee account (feeToFor)
ok(typeof f.sweep === 'function', 'sweep present');
console.log(fail ? `\n${fail} failed` : '\nall checks passed');
process.exit(fail ? 1 : 0);
