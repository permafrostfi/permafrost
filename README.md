# Permafrost

A non-custodial Solana vault holding tokenised Nvidia, Alphabet, Microsoft and
Meta (Backed xStocks, Token-2022) in equal weights. Investors deposit USDC or
USDT and receive units of the Permafrost AI Fund (PAIF); they redeem PAIF for
USDC or USDT. Live at https://permafrostfi.app.

**Unaudited.** Use at your own risk. Tokenised stocks carry issuer (Backed) risk.

## On-chain

| | address |
|---|---|
| Program | `EDp2AwfRiWEbM3K1bF5SY5SJGcFTjBZRPENKXk7Eoy61` |
| PAIF mint | `DAehWqFcR9gqNzh2YX6PhRQP6289HKqEHYE1ND73gC1W` |
| Vault | `p2LZebVEieKgQUxmEdSwVFKAwKHjf1CobksbdKFQdQt` |

- **The program is immutable.** Its upgrade authority was removed on 29 Nov 2026
  in transaction
  [`5CrFktRf…`](https://solscan.io/tx/5CrFktRfs2aw7kQsKSSrUUDqLSizxxapQGHFZidPnh2sJcVvU8Er5rRUNuJEWoSeHk4M5wQKTrPS9qu12jiM8aeE).
  Check the current state on the
  [program page](https://explorer.solana.com/address/EDp2AwfRiWEbM3K1bF5SY5SJGcFTjBZRPENKXk7Eoy61)
  or with `solana program show EDp2AwfRiWEbM3K1bF5SY5SJGcFTjBZRPENKXk7Eoy61`.
- Frozen code: built from `program/programs/permafrost` at the `v5` merge.
  The deployed ELF is 890,136 bytes, SHA-256 `8a72aacd57e69561322199eb2a51d70c4d3803ae7329b75f8bc1dfff3fde2ad5`
  (890,121 bytes without trailing zero padding: `3ede50e3209b26ca…`).
- The admin key keeps seven powers and nothing else: deposit cap, bonus
  (discount) settings, bonus pool, fees (with a delay), handing over the admin
  key, a one-way wind-down (withdrawals stay open forever), and changing the
  swap program used for orders (30-day delay). It cannot move investors' funds.

## Code map

| path | what it is |
|---|---|
| `program/programs/permafrost/` | The Anchor program (`lib.rs`, `orders.rs`). |
| `program/tests/` | LiteSVM test suites (`test_v1` … `test_v5`), mainnet-route simulation. |
| `site/` | Website (Vercel): app, read layer, gas service (`site/api/`). |
| `tools/` | Address derivation, chain verification, gas-service and browser tests. |

## License

Apache License 2.0; see [`LICENSE`](LICENSE). If you redistribute this code or
work derived from it, keep the [`NOTICE`](NOTICE) file (Apache 2.0, section 4(d)),
which credits Permafrost. The license does not grant use of the Permafrost name
or marks (section 6).

## Arithmetic core (original research)

### Layout

| path | what it is |
|---|---|
| `permafrost_reference.py` | Executable reference. The Rust must match it bit for bit. |
| `permafrost-core/` | Rust arithmetic crate, no Solana dependencies. Drops into the Anchor program as a library. |
| `gen_vectors.py`, `permafrost_test_vectors.json` | Spec vectors V1–V16. **Frozen.** |
| `gen_discount_vectors.py`, `permafrost_discount_vectors.json` | Discount-mode vectors D0–D6. |
| `diffcheck.py`, `run_campaign.sh` | Differential harness: Rust generator vs Python reference. |
| `discount_fuzz.py` | Reference-side fuzz of discount mode, properties P1–P5. |
| `pyth_feed_check.py`, `jupiterz_probe.py` | Read-only probes of live oracle and router state. |

### Run the tests

```bash
cd permafrost-core && cargo test --release          # 46 tests
cd .. && python3 discount_fuzz.py 20000             # discount mode, P1–P5
./run_campaign.sh 250000 40                         # ~12 min, must end 0 MISMATCHES
```

Every number in the differential harness crosses as a decimal string:
intermediates reach 10^36 and a JSON number stops being exact above 2^53.

## Known open issue

The liquid discount path is farmable at zero fees by cycling deposit → redeem.
Fix pending a design decision; see the project notes. The locked path is
unaffected.
