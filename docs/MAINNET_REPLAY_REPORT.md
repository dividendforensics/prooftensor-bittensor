# Mainnet Epoch Replay Report (2026-12-24)

- Non-root subnets attempted: **143** (replayed: **143**, RPC errors: **0**)
- All subnets within `0.01%` max dividend error: **131 / 143** (91.61%)
- Yuma single-mechanism within `0.01%`: **123 / 123 (100.0%)**
- All single-mechanism (Yuma + Null) within `0.01%`: **126 / 133 (94.74%)**
- `EpochConsensus::Null` subnets within `0.01%`: **3 / 11** (residual arises because on-chain `StakeWeight` is `min_stake`-filtered at `run_epoch.rs:755` while Null dividends use unfiltered `total_stake` at `run_epoch.rs:933`)
- Multi-mechanism within `0.01%`: **5 / 10**

## Subnets >= 0.01% Error (Transparent Disclosure)

| NetUID | Block | Mech | Consensus | Yuma3 | LA | Max Div Err | Max Inc Err | L1/2 | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 58 | 9792199 | 1 | null | True | False | 0.3249% | 0.0020% | 0.5472% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |
| 44 | 9792063 | 2 | yuma | False | False | 0.2477% | 0.0011% | 0.2485% | Multi-mechanism aggregation / clearing residual |
| 87 | 9792020 | 2 | yuma | False | False | 0.1433% | 0.0000% | 0.1848% | Multi-mechanism aggregation / clearing residual |
| 3 | 9792104 | 1 | null | False | False | 0.0794% | 0.0098% | 0.0794% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |
| 24 | 9792083 | 1 | null | False | False | 0.0783% | 0.0014% | 0.1246% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |
| 116 | 9792276 | 1 | null | True | False | 0.0709% | 0.0009% | 0.1192% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |
| 37 | 9792070 | 1 | null | False | False | 0.0470% | 0.0004% | 0.0675% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |
| 120 | 9791987 | 2 | null | False | False | 0.0435% | 0.0020% | 0.0443% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |
| 107 | 9792000 | 2 | yuma | False | False | 0.0386% | 0.0071% | 0.0423% | Multi-mechanism aggregation / clearing residual |
| 46 | 9792061 | 1 | null | True | False | 0.0263% | 0.0015% | 0.0433% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |
| 93 | 9792014 | 2 | yuma | False | False | 0.0224% | 0.0008% | 0.0244% | Multi-mechanism aggregation / clearing residual |
| 42 | 9792065 | 1 | null | False | False | 0.0217% | 0.0007% | 0.0505% | Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight` |

## Full Results Table

| NetUID | Block | N | Mech | Consensus | Yuma3 | LA | Max Div Err | Max Inc Err | Pass (<0.01%) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 9792116 | 256 | 1 | yuma | False | False | 0.0042% | 0.0007% | PASS |
| 2 | 9792105 | 256 | 1 | yuma | True | True | 0.0010% | 0.0024% | PASS |
| 3 | 9792104 | 1310 | 1 | null | False | False | 0.0794% | 0.0098% | FAIL |
| 4 | 9792103 | 256 | 1 | yuma | False | False | 0.0017% | 0.0012% | PASS |
| 5 | 9792102 | 256 | 1 | yuma | False | False | 0.0032% | 0.0011% | PASS |
| 6 | 9792101 | 256 | 1 | yuma | False | False | 0.0013% | 0.0025% | PASS |
| 7 | 9791872 | 256 | 1 | yuma | True | False | 0.0010% | 0.0000% | PASS |
| 8 | 9792099 | 256 | 1 | yuma | False | False | 0.0022% | 0.1293% | PASS |
| 9 | 9792098 | 256 | 1 | yuma | False | False | 0.0026% | 0.0003% | PASS |
| 10 | 9792097 | 256 | 1 | yuma | False | False | 0.0051% | 0.0000% | PASS |
| 11 | 9792096 | 256 | 1 | yuma | False | False | 0.0010% | 0.0019% | PASS |
| 12 | 9792095 | 64 | 2 | yuma | True | False | 0.0014% | 0.0039% | PASS |
| 13 | 9792094 | 256 | 1 | yuma | False | False | 0.0024% | 0.1407% | PASS |
| 14 | 9792093 | 256 | 1 | yuma | True | False | 0.0000% | 0.0000% | PASS |
| 15 | 9792092 | 256 | 1 | yuma | True | True | 0.0011% | 0.0000% | PASS |
| 16 | 9792087 | 84 | 1 | yuma | True | False | 0.0004% | 0.0000% | PASS |
| 17 | 9792090 | 256 | 1 | yuma | False | False | 0.0024% | 0.0000% | PASS |
| 18 | 9790413 | 257 | 1 | yuma | False | False | 0.0018% | 0.0150% | PASS |
| 19 | 9788129 | 256 | 1 | yuma | False | False | 0.0011% | 0.0038% | PASS |
| 20 | 9792088 | 256 | 1 | yuma | False | False | 0.0027% | 0.0000% | PASS |
| 21 | 9792086 | 256 | 1 | yuma | False | False | 0.0021% | 0.0066% | PASS |
| 22 | 9792085 | 256 | 1 | yuma | False | False | 0.0015% | 0.0000% | PASS |
| 23 | 9792084 | 256 | 1 | null | False | False | 0.0061% | 0.0000% | PASS |
| 24 | 9792083 | 1024 | 1 | null | False | False | 0.0783% | 0.0014% | FAIL |
| 25 | 9792082 | 256 | 1 | yuma | False | False | 0.0026% | 0.0109% | PASS |
| 26 | 9791831 | 228 | 1 | yuma | True | False | 0.0009% | 0.0003% | PASS |
| 27 | 9792080 | 256 | 1 | yuma | True | False | 0.0011% | 0.0000% | PASS |
| 28 | 9792079 | 256 | 1 | yuma | False | False | 0.0012% | 0.0057% | PASS |
| 29 | 9792078 | 256 | 1 | yuma | False | False | 0.0014% | 0.0000% | PASS |
| 30 | 9792077 | 70 | 1 | yuma | False | False | 0.0026% | 0.0426% | PASS |
| 31 | 9792076 | 256 | 1 | yuma | False | False | 0.0020% | 0.0012% | PASS |
| 32 | 9792075 | 256 | 1 | yuma | False | False | 0.0006% | 0.0645% | PASS |
| 33 | 9792074 | 256 | 1 | yuma | False | False | 0.0011% | 0.0000% | PASS |
| 34 | 9792073 | 256 | 1 | yuma | False | False | 0.0004% | 0.0014% | PASS |
| 35 | 9791846 | 256 | 1 | yuma | True | False | 0.0010% | 0.0014% | PASS |
| 36 | 9792043 | 87 | 1 | yuma | True | False | 0.0010% | 0.0022% | PASS |
| 37 | 9792070 | 256 | 1 | null | False | False | 0.0470% | 0.0004% | FAIL |
| 38 | 9792144 | 256 | 1 | yuma | False | False | 0.0031% | 0.0000% | PASS |
| 39 | 9792068 | 256 | 1 | yuma | False | False | 0.0025% | 0.0015% | PASS |
| 40 | 9792067 | 256 | 1 | yuma | True | False | 0.0012% | 0.0000% | PASS |
| 41 | 9792066 | 256 | 1 | yuma | False | False | 0.0026% | 0.0218% | PASS |
| 42 | 9792065 | 440 | 1 | null | False | False | 0.0217% | 0.0007% | FAIL |
| 43 | 9792064 | 256 | 1 | yuma | False | False | 0.0002% | 0.0000% | PASS |
| 44 | 9792063 | 256 | 2 | yuma | False | False | 0.2477% | 0.0011% | FAIL |
| 45 | 9792062 | 256 | 1 | yuma | False | False | 0.0027% | 0.0584% | PASS |
| 46 | 9792061 | 256 | 1 | null | True | False | 0.0263% | 0.0015% | FAIL |
| 47 | 9792193 | 256 | 1 | yuma | True | False | 0.0000% | 0.0565% | PASS |
| 48 | 9792059 | 256 | 1 | yuma | False | False | 0.0055% | 0.0013% | PASS |
| 49 | 9792058 | 256 | 1 | yuma | False | False | 0.0036% | 0.0010% | PASS |
| 50 | 9792057 | 256 | 1 | yuma | False | False | 0.0019% | 0.0360% | PASS |
| 51 | 9792056 | 256 | 1 | yuma | False | False | 0.0013% | 0.0607% | PASS |
| 52 | 9792055 | 256 | 1 | yuma | False | False | 0.0048% | 0.0000% | PASS |
| 53 | 9792054 | 256 | 1 | yuma | False | False | 0.0024% | 0.0015% | PASS |
| 54 | 9792053 | 256 | 1 | yuma | False | False | 0.0028% | 0.0421% | PASS |
| 55 | 9792052 | 256 | 1 | yuma | False | False | 0.0008% | 0.0000% | PASS |
| 56 | 9792051 | 256 | 1 | yuma | False | False | 0.0024% | 0.0028% | PASS |
| 57 | 9792182 | 10 | 1 | null | True | False | 0.0000% | 0.0000% | PASS |
| 58 | 9792199 | 583 | 1 | null | True | False | 0.3249% | 0.0020% | FAIL |
| 59 | 9791912 | 256 | 1 | yuma | True | False | 0.0003% | 0.0000% | PASS |
| 60 | 9792047 | 256 | 1 | yuma | False | False | 0.0030% | 0.0008% | PASS |
| 61 | 9792046 | 256 | 1 | yuma | False | False | 0.0008% | 0.0377% | PASS |
| 62 | 9792045 | 256 | 1 | yuma | False | False | 0.0048% | 0.0000% | PASS |
| 63 | 9792044 | 256 | 1 | yuma | False | False | 0.0035% | 0.0005% | PASS |
| 64 | 9792043 | 256 | 1 | yuma | False | False | 0.0019% | 0.0014% | PASS |
| 65 | 9792042 | 256 | 1 | yuma | False | False | 0.0031% | 0.0000% | PASS |
| 66 | 9792041 | 256 | 1 | yuma | False | False | 0.0011% | 0.0000% | PASS |
| 67 | 9792040 | 256 | 1 | yuma | False | False | 0.0029% | 0.0177% | PASS |
| 68 | 9792039 | 64 | 2 | yuma | False | False | 0.0009% | 0.0000% | PASS |
| 69 | 9792038 | 256 | 1 | yuma | True | False | 0.0000% | 0.0000% | PASS |
| 70 | 9791913 | 128 | 2 | yuma | True | False | 0.0016% | 0.0000% | PASS |
| 71 | 9792036 | 256 | 1 | yuma | True | False | 0.0006% | 0.0000% | PASS |
| 72 | 9792035 | 256 | 1 | yuma | False | False | 0.0022% | 0.0014% | PASS |
| 73 | 9792034 | 256 | 1 | yuma | False | False | 0.0031% | 0.0000% | PASS |
| 74 | 9792033 | 256 | 1 | yuma | False | True | 0.0039% | 0.0000% | PASS |
| 75 | 9792032 | 256 | 1 | yuma | False | False | 0.0026% | 0.2086% | PASS |
| 76 | 9792168 | 256 | 1 | yuma | True | False | 0.0010% | 0.0000% | PASS |
| 77 | 9792030 | 256 | 1 | yuma | False | False | 0.0034% | 0.0022% | PASS |
| 78 | 9792166 | 256 | 1 | yuma | True | False | 0.0000% | 0.0000% | PASS |
| 79 | 9792028 | 256 | 1 | yuma | False | False | 0.0000% | 0.0023% | PASS |
| 80 | 9792027 | 256 | 1 | yuma | False | False | 0.0019% | 0.0027% | PASS |
| 81 | 9792026 | 256 | 1 | yuma | False | False | 0.0016% | 0.0125% | PASS |
| 82 | 9792018 | 82 | 1 | yuma | True | False | 0.0000% | 0.0018% | PASS |
| 83 | 9792024 | 256 | 1 | yuma | False | False | 0.0011% | 0.0021% | PASS |
| 84 | 9792159 | 256 | 1 | yuma | True | False | 0.0013% | 0.0036% | PASS |
| 85 | 9792022 | 256 | 1 | yuma | False | False | 0.0018% | 0.0008% | PASS |
| 86 | 9792153 | 11 | 1 | yuma | True | False | 0.0009% | 0.0000% | PASS |
| 87 | 9792020 | 256 | 2 | yuma | False | False | 0.1433% | 0.0000% | FAIL |
| 88 | 9792019 | 256 | 1 | yuma | False | False | 0.0062% | 0.0043% | PASS |
| 89 | 9792019 | 256 | 2 | yuma | False | False | 0.0043% | 0.0162% | PASS |
| 90 | 9792180 | 165 | 1 | yuma | True | False | 0.0014% | 0.0000% | PASS |
| 91 | 9792016 | 256 | 1 | yuma | False | False | 0.0019% | 0.0009% | PASS |
| 92 | 9792048 | 256 | 1 | yuma | True | False | 0.0008% | 0.0197% | PASS |
| 93 | 9792014 | 256 | 2 | yuma | False | False | 0.0224% | 0.0008% | FAIL |
| 94 | 9792013 | 256 | 1 | yuma | False | False | 0.0015% | 0.0013% | PASS |
| 95 | 9792012 | 256 | 1 | yuma | False | False | 0.0049% | 0.0000% | PASS |
| 96 | 9792011 | 256 | 1 | yuma | True | True | 0.0009% | 0.0063% | PASS |
| 97 | 9792010 | 256 | 1 | yuma | False | False | 0.0011% | 0.0010% | PASS |
| 98 | 9792009 | 256 | 1 | yuma | False | False | 0.0013% | 0.0000% | PASS |
| 99 | 9792001 | 256 | 1 | yuma | True | False | 0.0000% | 0.0000% | PASS |
| 100 | 9792007 | 256 | 1 | yuma | False | False | 0.0004% | 0.0000% | PASS |
| 101 | 9792006 | 256 | 1 | yuma | False | False | 0.0034% | 0.0013% | PASS |
| 102 | 9792005 | 256 | 1 | yuma | False | False | 0.0008% | 0.0006% | PASS |
| 103 | 9792007 | 256 | 1 | yuma | True | False | 0.0003% | 0.0011% | PASS |
| 104 | 9792003 | 64 | 2 | yuma | False | False | 0.0000% | 0.0000% | PASS |
| 105 | 9792002 | 256 | 1 | yuma | False | False | 0.0009% | 0.1178% | PASS |
| 106 | 9792001 | 256 | 1 | yuma | True | True | 0.0018% | 0.0005% | PASS |
| 107 | 9792000 | 100 | 2 | yuma | False | False | 0.0386% | 0.0071% | FAIL |
| 108 | 9791905 | 256 | 1 | yuma | True | False | 0.0011% | 0.0000% | PASS |
| 109 | 9792137 | 256 | 1 | yuma | True | False | 0.0000% | 0.0000% | PASS |
| 110 | 9791997 | 256 | 1 | yuma | False | False | 0.0055% | 0.0011% | PASS |
| 111 | 9791996 | 256 | 1 | yuma | False | True | 0.0010% | 0.0014% | PASS |
| 112 | 9791995 | 256 | 1 | yuma | False | False | 0.0020% | 0.0000% | PASS |
| 113 | 9792129 | 256 | 1 | yuma | True | False | 0.0009% | 0.0000% | PASS |
| 114 | 9791993 | 256 | 1 | yuma | False | False | 0.0016% | 0.0040% | PASS |
| 115 | 9791992 | 256 | 1 | yuma | True | False | 0.0017% | 0.0000% | PASS |
| 116 | 9792276 | 512 | 1 | null | True | False | 0.0709% | 0.0009% | FAIL |
| 117 | 9791990 | 209 | 1 | yuma | True | True | 0.0011% | 0.0149% | PASS |
| 118 | 9791989 | 256 | 1 | yuma | False | False | 0.0050% | 0.0013% | PASS |
| 119 | 9791988 | 256 | 1 | yuma | True | False | 0.0014% | 0.0000% | PASS |
| 120 | 9791987 | 1000 | 2 | null | False | False | 0.0435% | 0.0020% | FAIL |
| 121 | 9791986 | 256 | 1 | yuma | False | False | 0.0033% | 0.0000% | PASS |
| 122 | 9791985 | 103 | 1 | yuma | True | False | 0.0003% | 0.0005% | PASS |
| 123 | 9791984 | 256 | 1 | yuma | False | False | 0.0012% | 0.1001% | PASS |
| 124 | 9791983 | 256 | 1 | yuma | False | False | 0.0049% | 0.0000% | PASS |
| 125 | 9791982 | 256 | 1 | yuma | False | False | 0.0024% | 0.0018% | PASS |
| 126 | 9791981 | 256 | 1 | yuma | False | False | 0.0020% | 0.0000% | PASS |
| 127 | 9791980 | 256 | 1 | yuma | False | False | 0.0037% | 0.0004% | PASS |
| 128 | 9791979 | 256 | 1 | yuma | False | False | 0.0023% | 0.0010% | PASS |
| 129 | 9791970 | 244 | 1 | yuma | True | False | 0.0013% | 0.0000% | PASS |
| 130 | 9792209 | 256 | 1 | yuma | True | False | 0.0006% | 0.0000% | PASS |
| 131 | 9792031 | 13 | 1 | yuma | True | False | 0.0009% | 0.0006% | PASS |
| 132 | 9792207 | 256 | 1 | yuma | True | False | 0.0000% | 0.0049% | PASS |
| 133 | 9791983 | 38 | 1 | yuma | True | True | 0.0008% | 0.0000% | PASS |
| 134 | 9792213 | 256 | 1 | yuma | True | False | 0.0005% | 0.0000% | PASS |
| 135 | 9792292 | 6 | 1 | null | True | False | 0.0000% | 0.0010% | PASS |
| 136 | 9792233 | 43 | 1 | yuma | True | False | 0.0000% | 0.0000% | PASS |
| 137 | 9792216 | 111 | 1 | yuma | True | False | 0.0000% | 0.0001% | PASS |
| 138 | 9792057 | 213 | 1 | yuma | True | False | 0.0025% | 0.0000% | PASS |
| 139 | 9791917 | 50 | 1 | yuma | True | False | 0.0002% | 0.0000% | PASS |
| 140 | 9792251 | 30 | 1 | yuma | True | False | 0.0006% | 0.0004% | PASS |
| 141 | 9792203 | 4 | 1 | yuma | True | False | 0.0007% | 0.0003% | PASS |
| 142 | 9791929 | 151 | 1 | yuma | True | False | 0.0034% | 0.0000% | PASS |
| 143 | 9792235 | 1 | 1 | yuma | True | False | 0.0000% | 0.0000% | PASS |
