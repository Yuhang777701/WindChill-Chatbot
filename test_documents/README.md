# Test Documents

Consolidated test corpus for revision comparison and downstream (parent → child) impact analysis.

Every file is a **copy of the authentic downloaded original** from the shared document library
(`demo/state/wrs-chat/library/files`, keyed by sha256). Copies are verified by sha256 against the
source library — see `manifest.json` for the per-file digests.

## Corpus

### `st1126-2` — comparison AC → AD (parent: DOCX)
| Role | File | Description |
|------|------|-------------|
| parent old | `ST1126-2_AC.docx` | Revision AC |
| parent new | `ST1126-2_AD.docx` | Revision AD |
| child 1 | `children/10404100_V.docx` | |
| child 2 | `children/CC0302_AE.docx` | |
| child 3 | `children/D0000153955_AH.docx` | |
| child 4 | `children/FMITW015_D.doc` | |
| child 5 | `children/QPR00029_M.docx` | Re-uploaded copy; same content as legacy QPR00029 N (only revision label changed) |
| child 6 | `children/RPSGL001_AC.docx` | |
| child 7 | `children/RQIDC001_AV.docx` | Re-uploaded copy; same content as legacy RQIDC001 AY (only revision label changed) |

> Note: uses the current labels `QPR00029 M` and `RQIDC001 AV` (the re-uploaded versions whose
> content matches the legacy `QPR00029 N` / `RQIDC001 AY` fixtures).

### `81440885` — comparison H.3 → J.3 (parent: PDF)
| Role | File |
|------|------|
| parent old | `81440885_H.3.pdf` |
| parent new | `81440885_J.3.pdf` |
| child 1 | `children/D2000050524_A.5.xlsx` |
| child 2 | `children/D2000050811_A.4.xlsx` |
| child 3 | `children/D0000463883_B.9.xlsx` |

### `81453343` — comparison AN.4 → AP.5 (parent: PDF)
| Role | File |
|------|------|
| parent old | `81453343_AN.4.pdf` |
| parent new | `81453343_AP.5.pdf` |

> No downstream child documents were recorded in the saved state for this parent.

### `81457273` — comparison AA.5 → AB.3 (parent: PDF)
| Role | File |
|------|------|
| parent old | `81457273_AA.5.pdf` |
| parent new | `81457273_AB.3.pdf` |
| child 1 | `children/D2000004040_B.5.pdf` |
| child 2 | `children/D0000398109_E.9.pdf` |
| child 3 | `children/D2000002782_C.8.pdf` |
| child 4 | `children/D2000026091_A.10.pdf` |
| child 5 | `children/D0000398114_E.8.pdf` |
| child 6 | `children/D0000398107_E.10.xlsx` |

## Integrity

`manifest.json` lists every file with its sha256 digest, verified equal to the source library entry.