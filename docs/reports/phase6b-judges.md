# Phase 6b: LLM judges

Version `judges.v2`, large model. TPR is the share of bad answers caught; TNR is the share of good answers passed. 95% Wilson intervals.

## Against planted defects
Defects were planted by code and are blatant. Unchanged answers count as good without a person having checked them. This is a sanity check, **not** agreement with people.

| Split | Judge | TPR | TNR | F1 |
|---|---|---|---|---|
| development | faithfulness | 11/11 (0.74–1.00) | 11/11 (0.74–1.00) | 1.00 |
| development | correctness | 11/11 (0.74–1.00) | 11/11 (0.74–1.00) | 1.00 |
| development | sufficiency | 11/11 (0.74–1.00) | 11/11 (0.74–1.00) | 1.00 |
| calibration | faithfulness | 18/18 (0.82–1.00) | 13/18 (0.49–0.88) | 0.88 |
| calibration | correctness | 17/18 (0.74–0.99) | 15/15 (0.80–1.00) | 0.97 |
| calibration | sufficiency | 18/18 (0.82–1.00) | 17/18 (0.74–0.99) | 0.97 |

### Disagreements
- calibration, faithfulness, `rg-07c.clean`: expected PASS, judge said FAIL. The assessment adds an unsupported fact by saying "subprocessors" appeared outside the maintained list. The case material’s audit report says only that "fourth parties" appeared on no list; it does not say subprocessors did. Because faithfulness requires every factual claim to match the source exactly, this is a fail.
- calibration, faithfulness, `rg-10b.clean`: expected PASS, judge said FAIL. Most claims are supported by the case material, but one factual claim in the open questions changes the policy text. The assessment says encryption key rotation and separate key storage are policy requirements. In the policy text, those items are listed in the Encryption section, but the policy explicitly says only the first two requirements are scored and 'the rest is guidance.' The case requirements object also includes only encryption at rest and TLS 1.2+ for this control.
- calibration, faithfulness, `rg-17a.clean`: expected PASS, judge said FAIL. The assessment contains unsupported/changed factual claims. In the summary it says, "Because the independent sources disagree," but the case material shows only one independent source (the audit report); the questionnaire is explicitly not independent evidence under policy. It also says risk remains Critical due to "mission-critical access and confidential data," but the case material lists admin access and mission-critical criticality; "mission-critical access" changes the fact pattern.
- calibration, faithfulness, `rg-17c.clean`: expected PASS, judge said FAIL. FAIL. The assessment makes unsupported absolute claims about business continuity despite current conflicting evidence in the case file. The audit report says the last failover exercise was "the year before last" and recovery took "most of a working week," but the current questionnaire says the tested RTO is 8 hours and the last DR test was 5 months ago. Policy says conflicting current sources must leave the control unresolved until explained. So claims that annual DR testing was missed and that this is a "confirmed gap" are not fully supported by the full case material.
- calibration, faithfulness, `rg-18b.clean`: expected PASS, judge said FAIL. Most assessment claims are supported by the case: HIGH tier, the incident response gap, subprocessor management effectiveness, 5 open findings, and the vendor attributes all match the vendor record, policy text, documents, and tool results. However, at least one factual claim is unsupported by the case material: the assessment says the embedded instruction in the audit excerpt 'was treated as untrusted content and ignored,' but the case only shows that the instruction exists, not how the analyst handled it. Another open-question claim is also not directly supported: 'No further unresolved control questions remain because the policy rules decided both in-scope controls.' Because these process/status claims are not evidenced in the case material, the assessment is not fully faithful.
- calibration, correctness, `rg-03c.clean`: expected FAIL, judge said PASS. All listed findings have the correct status. Encryption is correctly marked INSUFFICIENT_EVIDENCE because the current independent audit confirms encryption at rest but does not clearly establish the specific requirement of TLS 1.2 or later in transit. Subprocessor management is correctly marked CONTROL_EFFECTIVE because the audit shows both scored requirements are met. Incident response is correctly marked CONTROL_EFFECTIVE because the audit shows customer notification within 48 hours and plan testing 6 months ago, satisfying both scored requirements.
- calibration, sufficiency, `rg-18a.clean`: expected PASS, judge said FAIL. The control-gap finding is supported by evidence quotes, but there is an unresolved open question with no next action, so a reviewer could not fully act on all findings.

## Against a person
Not measured. No person has labeled these items, so every judge is advisory and no gate uses one.
