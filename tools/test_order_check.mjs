/* /api/order's acceptance check on the user's one transaction (site/api/order.js),
 * including Phantom's Lighthouse assertions.   node tools/test_order_check.mjs */
import web3 from '@solana/web3.js';
import { createHash } from 'node:crypto';
import { checkOrderTx } from '../site/api/order.js';
import { parseTransaction } from '../site/api/_lib/tx.js';

const PROGRAM = 'EDp2AwfRiWEbM3K1bF5SY5SJGcFTjBZRPENKXk7Eoy61';
const LH = new web3.PublicKey('L2TExMFKdjpN9kozasaurPirfHy9P8sbXoAN1qA3S95');
const gas = web3.Keypair.generate(), user = web3.Keypair.generate();
const disc = (n) => createHash('sha256').update(`global:${n}`).digest().subarray(0, 8);
let failures = 0;
const ok = (c, l, d = '') => { console.log(`${c ? '  pass' : '  FAIL'}  ${l}${d ? '  ' + d : ''}`); if (!c) failures++; };
const orderIx = () => {
  const data = Buffer.alloc(8 + 8 + 8 + 32 + 32 + 8 + 8 + 8);
  disc('order_invest').copy(data, 0);
  data.writeBigInt64LE(BigInt(Math.floor(Date.now() / 1000) + 600), data.length - 8);
  return new web3.TransactionInstruction({ programId: new web3.PublicKey(PROGRAM), data, keys: [
    { pubkey: user.publicKey, isSigner: true, isWritable: false }, { pubkey: gas.publicKey, isSigner: true, isWritable: true },
    { pubkey: web3.Keypair.generate().publicKey, isSigner: false, isWritable: true }] });
};
const lighthouse = (k, op = 7) => new web3.TransactionInstruction({ programId: LH, data: Buffer.from([op, 7, 7]), keys: [{ pubkey: k, isSigner: false, isWritable: false }] });
const build = (ixs) => {
  const msg = new web3.TransactionMessage({ payerKey: gas.publicKey, recentBlockhash: web3.Keypair.generate().publicKey.toBase58(), instructions: ixs }).compileToV0Message();
  return parseTransaction(new web3.VersionedTransaction(msg).serialize());
};
const run = (ixs) => { try { return checkOrderTx(build(ixs), gas.publicKey.toBase58(), PROGRAM); } catch (e) { return { error: e.message }; } };

let r = run([orderIx()]);
ok(r.name === 'order_invest', 'plain order accepted', r.error || '');
r = run([orderIx(), lighthouse(user.publicKey)]);
ok(r.name === 'order_invest', "order + Phantom's Lighthouse assertion accepted (the reported failure)", r.error || '');
r = run([orderIx(), lighthouse(gas.publicKey, 5)]);
ok(!r.error, 'Lighthouse assertion reading the gas key accepted', r.error);
r = run([lighthouse(gas.publicKey, 0), orderIx()]);
ok(/gas key/.test(r.error || ''), 'Lighthouse memory write naming the gas key refused', r.error);
r = run([lighthouse(user.publicKey, 0), orderIx(), lighthouse(user.publicKey, 4)]);
ok(!r.error, 'Lighthouse memory write + delta on the user accepted', r.error);
r = run([orderIx(), lighthouse(user.publicKey, 99)]);
ok(/unknown/.test(r.error || ''), 'unknown Lighthouse op refused', r.error);
r = run([orderIx(), new web3.TransactionInstruction({ programId: web3.SystemProgram.programId, keys: [], data: Buffer.from([2, 0, 0, 0]) })]);
ok(/not allowed/.test(r.error || ''), 'any other program still refused', r.error);
console.log(failures ? `\n${failures} FAILED` : '\nall checks passed');
process.exit(failures ? 1 : 0);
