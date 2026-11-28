/* Permafrost gas service — the checks. Pure: no network, no key.
 *
 * The gas service's key pays every transaction's fee and the rent of any new
 * token account, and tips Jito. It must never be usable for anything else. The
 * rule is positional: the gas key may appear ONLY as
 *   1. the fee payer (account 0 of every transaction),
 *   2. the payer of an associated-token-account create (account 0 of that instruction),
 *   3. the source of one System transfer to a Jito tip account, at most MAX_TIP lamports,
 *   4. the source of one System transfer to the USER of at most POSITION_RENT lamports,
 *      only in a transaction that also opens a locked position (deposit_locked) —
 *      the program makes the depositor pay the position account's rent.
 * Anywhere else — any other instruction, any other position, including inside an
 * address lookup table — and the whole bundle is refused. That one rule is what
 * stops a crafted transaction from moving the gas service's SOL or tokens: every
 * such move needs the gas key as a signer or authority in some other position.
 *
 * Then it prices what the bundle costs the gas service and refuses unless the
 * stablecoin paid to the gas service's own USDC/USDT accounts covers it — except
 * a lone claim, exit or redeem that creates no accounts, which the gas service pays
 * for (a few thousand lamports): the user may hold no stablecoin at that point.
 * A redeem burns PAIF, and getting PAIF back costs a paid deposit, so free redeems
 * can't be farmed. (Redeem became its own signing step on 28 Nov: Phantom warns
 * when a transaction in a batch can't simulate on its own.)
 */

export const LIMITS = {
  MAX_TXS: 5,                 // a Jito bundle
  MAX_TIP: 100_000,           // lamports, per bundle
  MAX_CU_PRICE: 50_000,       // micro-lamports per CU
  MAX_CU_LIMIT: 1_400_000,
  LAMPORTS_PER_SIGNATURE: 5000,
  RENT_ATA: 1_600_000,        // xStock account 179 B = 1,559,560 on 26 Nov (+2.6%); the client charges live rent x1.2
  MARGIN: 1.1,                // the client adds 1.2; accept down to 1.1
  POSITION_RENT: 1_170_000,   // upper bound: position account 81 B = 1,061,720 on 26 Nov, +10%
};

const DISC = {
  deposit_locked: [88, 91, 135, 52, 79, 190, 164, 141],
  claim_locked: [34, 206, 181, 23, 11, 207, 147, 90],
  exit_locked: [207, 93, 52, 157, 105, 252, 90, 187],
  redeem: [184, 12, 86, 149, 70, 196, 97, 225],
};
const isIx = (data, name) => data.length >= 8 && DISC[name].every((b, i) => data[i] === b);

export const ALLOWED_PROGRAMS = {
  ComputeBudget111111111111111111111111111111: 'compute-budget',
  ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL: 'ata',
  TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA: 'token',
  TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb: 'token-2022',
  JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4: 'jupiter',
  '11111111111111111111111111111111': 'system',
  // Phantom's wallet-assertion program (it adds these before the user signs). They
  // read and assert only; like every other instruction here they may not use the gas key.
  L2TExMFKdjpN9kozasaurPirfHy9P8sbXoAN1qA3S95: 'lighthouse',
};

const STABLE_DECIMALS = 6;

export class Refused extends Error {}
const refuse = (m) => { throw new Refused(m); };

/* txs: VersionedTransaction[]; resolveAlts(addr) → PublicKey[] (the table's
 * addresses); existing(set of base58) tells which token accounts already exist;
 * ctx: { relayer, programId, tipAccounts:Set, stableAccounts:{base58: mint},
 *        solUsd }. Returns { user, costLamports, paidUsd, needUsd }. */
export function check(txs, ctx, resolveAlts, existing, web3) {
  if (!Array.isArray(txs) || txs.length < 1 || txs.length > LIMITS.MAX_TXS) refuse('bundle must hold 1–5 transactions');
  const R = ctx.relayer;
  const allowed = { ...ALLOWED_PROGRAMS, [ctx.programId]: 'permafrost' };
  let user = null;
  let cost = 0;
  let tips = 0;
  let paidBase = 0n;
  const created = new Set();
  let blockhash = null;
  let settles = 0;        // claim / exit instructions
  let others = 0;         // any other permafrost / jupiter / token instruction
  let userGifts = 0;

  for (const [t, tx] of txs.entries()) {
    const m = tx.message;
    if (m.version !== 0) refuse(`tx ${t}: must be a v0 transaction`);
    if (blockhash === null) blockhash = m.recentBlockhash;
    else if (m.recentBlockhash !== blockhash) refuse('all transactions must share one blockhash');

    const statics = m.staticAccountKeys.map((k) => k.toBase58());
    if (statics[0] !== R) refuse(`tx ${t}: the gas service must be the fee payer`);
    const nSig = m.header.numRequiredSignatures;
    if (nSig !== 2) refuse(`tx ${t}: exactly two signers (gas service, user)`);
    if (user === null) user = statics[1];
    else if (statics[1] !== user) refuse('every transaction must be signed by the same user');
    if (statics.indexOf(R, 1) !== -1) refuse(`tx ${t}: gas key appears twice`);

    // Full account list: statics, then each table's writable picks, then readonly.
    const keys = [...statics];
    const writ = [];
    const ro = [];
    for (const l of m.addressTableLookups) {
      const table = resolveAlts(l.accountKey.toBase58());
      if (!table) refuse(`tx ${t}: unknown lookup table`);
      for (const i of l.writableIndexes) writ.push(table[i]?.toBase58() ?? refuse('bad lookup index'));
      for (const i of l.readonlyIndexes) ro.push(table[i]?.toBase58() ?? refuse('bad lookup index'));
    }
    keys.push(...writ, ...ro);
    if (keys.indexOf(R, 1) !== -1) refuse(`tx ${t}: gas key hidden in an account list`);

    let cuLimit = 200_000;
    let cuPrice = 0;
    const opensPosition = m.compiledInstructions.some((ci) => allowed[keys[ci.programIdIndex]] === 'permafrost' && isIx(ci.data, 'deposit_locked'));
    for (const [n, ci] of m.compiledInstructions.entries()) {
      const prog = keys[ci.programIdIndex];
      const kind = allowed[prog];
      if (!kind) refuse(`tx ${t} ix ${n}: program ${prog} not allowed`);
      const acc = ci.accountKeyIndexes.map((i) => keys[i]);
      const d = ci.data;
      const usesR = acc.map((k, i) => (k === R ? i : -1)).filter((i) => i >= 0);

      if (kind === 'compute-budget') {
        if (d[0] === 2) cuLimit = new DataView(d.buffer, d.byteOffset).getUint32(1, true);
        else if (d[0] === 3) cuPrice = Number(new DataView(d.buffer, d.byteOffset).getBigUint64(1, true));
        else refuse(`tx ${t} ix ${n}: compute-budget instruction ${d[0]} not allowed`);
        continue;
      }
      if (kind === 'ata') {
        // CreateIdempotent only: [payer, ata, owner, mint, system, token program].
        if (d.length !== 1 || d[0] !== 1) refuse(`tx ${t} ix ${n}: only create-idempotent`);
        if (acc[0] !== R) refuse(`tx ${t} ix ${n}: the gas service pays account creation`);
        if (usesR.length !== 1) refuse(`tx ${t} ix ${n}: gas key in a second position`);
        if (acc[2] === R) refuse(`tx ${t} ix ${n}: no accounts owned by the gas key`);
        if (!existing.has(acc[1]) && !created.has(acc[1])) { created.add(acc[1]); cost += LIMITS.RENT_ATA; }
        continue;
      }
      if (kind === 'system') {
        // Transfer (2) from the gas key: to a Jito tip account, or the position
        // rent to the user in a transaction that opens a locked position.
        const dv = new DataView(d.buffer, d.byteOffset);
        if (d.length !== 12 || dv.getUint32(0, true) !== 2) refuse(`tx ${t} ix ${n}: only a tip or position-rent transfer`);
        const lamports = Number(dv.getBigUint64(4, true));
        if (acc[0] === R && ctx.tipAccounts.has(acc[1])) { tips += lamports; cost += lamports; continue; }
        if (acc[0] === R && acc[1] === user && opensPosition && lamports <= LIMITS.POSITION_RENT && userGifts === 0) {
          userGifts++; cost += lamports; continue;
        }
        refuse(`tx ${t} ix ${n}: system transfer must be gas key → Jito tip, or the position rent to the user`);
      }
      if (kind === 'lighthouse') {
        // Phantom's safety checks: 2–17 are read-only assertions (may read the gas
        // key); 0/1 write memory and move lamports, so never with the gas key.
        if (d[0] === 0 || d[0] === 1) { if (usesR.length) refuse(`tx ${t} ix ${n}: wallet memory write names the gas key`); }
        else if (!(d[0] >= 2 && d[0] <= 17)) refuse(`tx ${t} ix ${n}: unknown wallet assertion`);
        continue;
      }
      if (usesR.length) refuse(`tx ${t} ix ${n}: gas key used by ${kind}`);
      if (kind === 'permafrost' && (isIx(d, 'claim_locked') || isIx(d, 'exit_locked') || isIx(d, 'redeem'))) settles++;
      else others++;
      if (kind === 'token') {
        // Count TransferChecked (12) into the gas service's own stable accounts.
        if (d[0] === 12 && ctx.stableAccounts[acc[2]] && ctx.stableAccounts[acc[2]] === acc[1]) {
          paidBase += new DataView(d.buffer, d.byteOffset).getBigUint64(1, true);
        }
      }
      // token-2022, jupiter and permafrost instructions never involve the gas key
      // (checked above); what they do with the user's own funds is the user's
      // signature's business.
    }
    if (cuPrice > LIMITS.MAX_CU_PRICE) refuse(`tx ${t}: priority fee above the cap`);
    if (cuLimit > LIMITS.MAX_CU_LIMIT) refuse(`tx ${t}: compute limit above the cap`);
    cost += nSig * LIMITS.LAMPORTS_PER_SIGNATURE + Math.ceil((cuLimit * cuPrice) / 1e6);
  }
  if (tips > LIMITS.MAX_TIP) refuse('tip above the cap');
  if (tips === 0) refuse('bundle must tip Jito');

  const needUsd = (cost / 1e9) * ctx.solUsd * LIMITS.MARGIN;
  const paidUsd = Number(paidBase) / 10 ** STABLE_DECIMALS;
  // A lone claim, exit or redeem, with nothing else that costs anything, rides free.
  const freeSettle = txs.length === 1 && settles === 1 && others === 0 && created.size === 0 && userGifts === 0;
  if (!freeSettle && paidUsd + 1e-9 < needUsd) refuse(`reimbursement $${paidUsd.toFixed(4)} below cost $${needUsd.toFixed(4)}`);
  return { user, costLamports: cost, paidUsd, needUsd, blockhash, freeSettle };
}
