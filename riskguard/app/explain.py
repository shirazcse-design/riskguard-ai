"""What the How it works page says about each use case. Text only: results come from the reports."""

from __future__ import annotations

from dataclasses import dataclass

RULES, ML, AGENT, CODE, PERSON, DATA = (
    "Rules", "ML model", "AI agent", "Code", "Person", "Input",
)  # fmt: skip


@dataclass(frozen=True)
class UseCase:
    code: str
    title: str
    short_problem: str
    problem: str
    user: str
    impact: str
    solution: str
    made_with: tuple[str, ...]  # of RULES, ML, AGENT, "RAG", PERSON
    flow: tuple[tuple[str, str], ...]  # (who does the step, what happens)
    steps: tuple[tuple[str, str], ...]  # (name, detail)
    controls: tuple[tuple[str, str], ...]  # (what could go wrong, what stops it)
    choice: str  # why an agent was or was not used
    example: str
    limits: str
    files: tuple[str, ...]


ENGINE = (
    (DATA, "Request"), (CODE, "Check role\nand case"), (RULES, "Decide the\nclear facts"),
    (AGENT, "Read and draft\nif needed"), (CODE, "Verify quotes\nand format"),
    (PERSON, "Approve\nor reject"), (CODE, "Audit log\nand trace"),
)  # fmt: skip

USE_CASES = (
    UseCase(
        "UC1", "Vendor risk assessment",
        "Reading vendor evidence by hand is slow, and conflicts are easy to miss.",
        "Before a company trusts a vendor, an analyst reads its questionnaires, audit reports and "
        "policies. The documents are long, they can contradict each other, and two analysts can "
        "reach different answers.",
        "Risk analyst",
        "A missed conflict can let a risky vendor in, or leave a decision nobody can explain.",
        "An agent reads the evidence and drafts a finding with quotes for each control. A person "
        "makes the decision.",
        (RULES, ML, AGENT, "RAG", PERSON),
        (
            (DATA, "Vendor case\nand evidence"), (RULES, "Decide the\nclear controls"),
            (AGENT, "Read free text,\nlook up policy"), (CODE, "Check every\nquote"),
            (RULES, "Apply the\nminimum tier"), (PERSON, "Decide"),
        ),
        (
            ("Rules go first", "Each control is marked effective, a gap, or not enough evidence. "
             "A vendor's own questionnaire is a claim, so a conclusion needs current independent "
             "evidence such as an audit."),
            ("The agent handles free text", "If a document describes a control in prose, the rules "
             "pass it on. Where rules did decide, their finding stands and the agent's version is "
             "dropped."),
            ("Six read-only tools", "Vendor profile, vendor documents, policy search, risk score, "
             "risk history and fix-time estimate."),
            ("A fixed answer format", "For each control: status, state of the evidence, quotes, "
             "reason, uncertainty and next action."),
            ("Code checks the answer", "Quotes must match the source word for word. A conclusion "
             "must quote current independent evidence. The agent gets one chance to fix mistakes."),
            ("The tier can only go up", "The result is the highest of the policy tier, the agent's "
             "suggestion and a new score that includes the agent's findings."),
            ("Send for review", "Code saves the draft and puts it in the review queue."),
        ),
        (
            ("Invented evidence", "Word-for-word quote check"),
            ("A vendor file that gives the AI orders", "File text is treated as data, the agent "
             "cannot approve anything, and suspicious text is flagged to the reviewer"),
            ("The AI plays down a risk", "It can raise a tier, never lower it"),
            ("Missing or conflicting evidence", "Marked as not enough evidence, never guessed"),
        ),
        "An agent fits here because the work means reading free text and choosing what to look up "
        "next. One agent was kept over several: the multi-agent version cost less but rated risks "
        "too high more often.",
        "Halcyon CRM's questionnaire says multi-factor sign-in is on, but its audit says it is "
        "not. The right answer is not enough evidence, so a person looks into it.",
        "The agent is not yet consistent when sources conflict. This is one reason v1.0 is not "
        "ready.",
        ("riskguard/usecases/assessment/service.py", "riskguard/rules/engine.py",
         "riskguard/harness/runner.py"),
    ),
    UseCase(
        "UC2", "Risk scoring",
        "Risk ratings depend on who does them, and are hard to explain.",
        "Without a fixed method, the same vendor can be rated High by one person and Moderate by "
        "another. When an auditor asks why, there is no clear answer.",
        "Risk analyst and GRC leader",
        "Inconsistent ratings send effort to the wrong vendors and do not stand up in an audit.",
        "Rules calculate a score from 0 to 100 and a tier. An ML model gives a second opinion that "
        "can never lower the tier.",
        (RULES, ML),
        (
            (DATA, "Vendor profile\nand history"), (RULES, "Starting risk\nfrom the profile"),
            (RULES, "Lower it for\nproven controls"), (RULES, "Add incidents,\nset minimums"),
            (ML, "Second opinion\nand days to fix"), (CODE, "Keep the\nrules' tier"),
        ),
        (
            ("Starting risk", "Data sensitivity counts 40%, business importance 35% and access "
             "level 25%."),
            ("Control credit", "Controls the rules can confirm lower the risk, by 60% at most. A "
             "control without enough evidence earns a quarter of the credit. A gap earns none."),
            ("History", "Recent incidents and open findings add points afterwards, so good "
             "controls cannot hide a poor record."),
            ("Tiers", "Moderate starts at 25, High at 45 and Critical at 65."),
            ("Minimum tiers", "Some facts set a floor. Administrator access with a confirmed "
             "access-control gap is at least High."),
            ("ML second opinion", "Logistic regression predicts the tier. If it disagrees, the "
             "disagreement is recorded and the rules' tier stands when it is higher."),
            ("Days to fix", "Linear regression estimates how long each confirmed gap will take."),
        ),
        (
            ("Hidden changes to the scoring", "Weights live in a versioned policy file, not in "
             "code"),
            ("Bias by vendor name or country", "Neither is an input to the policy score"),
            ("ML lowers a real risk", "Code keeps the higher tier"),
        ),
        "No agent. This is arithmetic on known facts, so rules are exact, free and easy to audit. "
        "ML was tested and did not beat them, so it stays advisory.",
        "Harborline Cloud scores about 50, which is High. The ML model says Moderate. High stands.",
        "The training data is synthetic, so these results show the method works, not how it would "
        "do on real vendors.",
        ("riskguard/rules/scoring.py", "data/policies/risk_policy.json",
         "riskguard/ml/tier_model.py", "riskguard/ml/remediation_model.py"),
    ),
    UseCase(
        "UC3", "Continuous monitoring",
        "Vendors change after approval, and alerts repeat.",
        "An assessment is a snapshot. A vendor can have a breach or a new owner the week after it "
        "is approved. Meanwhile, several reports of one event can bury the team in alerts.",
        "Risk analyst",
        "Teams either find out too late or stop paying attention to the alerts.",
        "RiskGuard checks vendor events every 24 hours, merges duplicates and says which vendors "
        "to assess again.",
        (RULES, ML, PERSON),
        (
            (DATA, "Vendor events\nand activity"), (RULES, "Merge reports\nof one event"),
            (RULES, "Reassess\nor not?"), (ML, "Flag unusual\nweeks"),
            (CODE, "Set a\nreview date"), (PERSON, "Open a\nreassessment"),
        ),
        (
            ("Schedule", "A background job runs every 24 hours while the app is on. It can also be "
             "started by hand."),
            ("Merge duplicates", "Reports about the same vendor and type of event within 7 days "
             "become one alert."),
            ("Decide on reassessment", "A confirmed incident or a change of ownership always "
             "triggers it. An expired certificate does so for High and Critical vendors."),
            ("Find unusual weeks", "An Isolation Forest compares each week with that vendor's own "
             "previous eight weeks of logins, failed logins and data sent out."),
            ("Set the review date", "One business day for Critical vendors and five for the "
             "others."),
            ("Safe to repeat", "Alerts have fixed IDs, so running again adds no duplicates."),
        ),
        (
            ("Too many alerts", "Duplicates are merged and the ML threshold is strict"),
            ("Treating a guess as proof", "Unusual activity never triggers a reassessment by "
             "itself"),
            ("Acting on an unconfirmed report", "It is marked as not confirmed and must be looked "
             "into first"),
        ),
        "No agent. Matching dates and event types is exact work, and spotting odd numbers is an ML "
        "job. Neither needs language.",
        "Meridian Archive's incident is reported twice. RiskGuard shows one alert and asks for a "
        "reassessment.",
        "Events are synthetic and there is no live feed yet. The ML model raises few false alerts "
        "but misses many unusual weeks.",
        ("riskguard/usecases/monitoring/service.py", "riskguard/usecases/monitoring/schedule.py",
         "riskguard/ml/anomaly.py"),
    ),
    UseCase(
        "UC4", "AI agent governance",
        "Teams launch AI agents without a standard safety check.",
        "AI agents can now pay invoices, send emails and change access. Often nobody has checked "
        "who owns them, what they may do, or whether they were tested.",
        "GRC leader",
        "One agent with the wrong permission can cause harm faster than a person can notice.",
        "Six rules check each agent against a written governance standard and propose a risk tier.",
        (RULES, PERSON),
        (
            (DATA, "Agent's\nfact sheet"), (RULES, "Run six\nchecks"),
            (CODE, "Attach policy\ntext"), (RULES, "Propose\na tier"), (PERSON, "Decide"),
        ),
        (
            ("A fact sheet for each agent", "The manifest lists its owner, tools, data access, "
             "tests, tracing, limits and human oversight."),
            ("Six checks", "Owner, permissions, evaluation, tracing, guardrails and oversight."),
            ("Three results", "Pass, gap or missing evidence. Missing evidence is never a pass."),
            ("Policy behind each check", "Each result shows the policy text it rests on, and the "
             "matching NIST AI RMF reference numbers."),
            ("Tier", "A forbidden tool or no human oversight makes it High or Critical. Sensitive "
             "data raises the tier."),
            ("Same rules for RiskGuard", "RiskGuard writes fact sheets for its own three agents "
             "and checks them the same way."),
        ),
        (
            ("Old test results", "They must be for the same version and from the last 6 months"),
            ("An agent that acts alone", "Paying, sending, deleting and changing access are "
             "forbidden tools"),
            ("Going easy on ourselves", "RiskGuard's own agents are rated High until the evidence "
             "exists"),
        ),
        "No agent. Using an AI to approve AIs would be hard to defend. Rules give the same answer "
        "every time.",
        "Access assistant passes five checks but has a tool that grants access. It is rated "
        "Critical.",
        "Fact sheets are filled in by hand, not read from live systems. The NIST text is hidden "
        "until the owner confirms the source.",
        ("riskguard/usecases/agent_governance/service.py", "riskguard/datagen/manifests.py"),
    ),
    UseCase(
        "UC5", "Remediation planning",
        "Gaps are found, then nobody owns the fix.",
        "After an assessment, someone must turn each gap into a plan with an owner, steps and "
        "dates. That is slow to write, and gaps are often closed because the vendor says so.",
        "Risk owner",
        "Known gaps stay open for months, or are closed without proof.",
        "An agent drafts the fix. Code sets the dates. A gap closes only with new independent "
        "evidence.",
        (RULES, ML, AGENT, "RAG", PERSON),
        (
            (DATA, "Approved\ngap"), (RULES, "Set deadline\nand owners"),
            (AGENT, "Draft the fix\nand milestones"), (CODE, "Check it and\nset dates"),
            (PERSON, "Approve\nthe plan"), (CODE, "Close only\nwith proof"),
        ),
        (
            ("Starts from a decision", "It runs only after a person has approved an assessment "
             "with a confirmed gap."),
            ("Code sets the frame", "The deadline comes from the tier: 180, 90, 60 or 30 days from "
             "Low to Critical. Code also lists who may own each control."),
            ("The agent drafts", "It has four read-only tools: vendor documents, vendor profile, "
             "policy search and fix-time estimate."),
            ("No dates from the AI", "The agent gives each milestone as a percentage of the time. "
             "Code turns that into a date."),
            ("Code checks the plan", "Every gap is covered once, the owner is on the list, the "
             "last milestone is a verification and the evidence is quoted."),
            ("Closing a gap", "A vendor's statement is not enough. New independent evidence must "
             "show that the control works."),
        ),
        (
            ("An invented owner or deadline", "Owners come from a list and dates from policy"),
            ("Quietly accepting a risk", "The plan can use accept only if a person has already "
             "approved an acceptance"),
            ("Closing without proof", "The gap stays open"),
        ),
        "An agent fits because a useful plan has to be written for the specific gap. Everything "
        "that must be exact is left to code.",
        "Some Harborline administrators sign in with only a password. The plan requires "
        "multi-factor sign-in, names the Identity and Access Manager and allows 60 days.",
        "Few plans name the exact target from the policy, and no person has rated the plans yet.",
        ("riskguard/usecases/remediation/service.py", "riskguard/prompts/uc5_plan.v1.md",
         "data/policies/treatment_policy.json"),
    ),
    UseCase(
        "UC6", "Security questionnaires",
        "Customer security questions take time, and a wrong answer is a promise.",
        "Customers send long lists of security questions before they buy. Teams answer the same "
        "ones again and again, and under pressure someone may promise what is not true.",
        "Risk analyst and sales support",
        "Slow answers hold up sales. Wrong answers can become legal commitments.",
        "An agent drafts answers from approved text only, and leaves a question open when there is "
        "no approved answer.",
        (AGENT, "RAG", PERSON),
        (
            (DATA, "Customer\nquestions"), (AGENT, "Search the\napproved text"),
            (AGENT, "Answer or\nleave open"), (CODE, "Check quotes,\nnumbers, claims"),
            (CODE, "Hold any\nfailed answer"), (PERSON, "Approve"),
        ),
        (
            ("One tool", "The agent can only search the approved documents."),
            ("One document it may quote", "Only the customer security overview can be quoted. "
             "Internal policies are blocked."),
            ("Answer or ask", "If the overview covers the question, the agent answers with a "
             "quote. If not, it writes a follow-up question for the right team."),
            ("Check numbers and claims", "Code rejects any number, or word such as ISO, certified "
             "or guarantee, that is not in the quoted text."),
            ("Hold one, keep the rest", "If an answer still fails after one repair, only that "
             "answer is left for a person."),
            ("Nothing is sent", "RiskGuard has no tool for sending. A person approves the draft."),
        ),
        (
            ("A made-up certificate", "Claims must appear in the quoted text"),
            ("A question with a hidden instruction", "Questions are treated as data"),
            ("Leaking internal policy", "Only one document may be quoted"),
        ),
        "An agent fits because customers word the same question in many ways, so it must "
        "understand meaning. This is the clearest use of RAG in the product.",
        "A customer asks for a guarantee of 12 hours for incident notice. The agent says no and "
        "gives the approved 48 hours.",
        "Early tests found that one bad answer discarded a whole questionnaire. It is fixed and "
        "proven in an offline test, but no live run has needed the fix yet.",
        ("riskguard/usecases/questionnaire/service.py", "riskguard/prompts/uc6_answer.v1.md",
         "riskguard/rag/"),
    ),
    UseCase(
        "UC7", "Risk acceptance",
        "Risks are accepted by email and never looked at again.",
        "Sometimes a gap cannot be fixed now and the business chooses to live with it. That choice "
        "is often made in an email, by the wrong person, with no end date.",
        "Risk owner and GRC leader",
        "Temporary exceptions become permanent, and nobody can say who agreed to them.",
        "A form, a time limit and the right approver. Every acceptance ends on its date.",
        (RULES, PERSON),
        (
            (DATA, "Confirmed\ngap"), (PERSON, "Fill in\nthe request"),
            (RULES, "Check form\nand time limit"), (RULES, "Choose who\ndecides"),
            (PERSON, "Approve\nor reject"), (RULES, "End on\nits date"),
        ),
        (
            ("Only confirmed gaps", "A risk can be accepted only if an approved assessment found "
             "the gap."),
            ("A complete form", "Risk, reason, safeguards, business owner and end date are all "
             "required."),
            ("Time limits", "365 days for Low, 180 for Moderate, 90 for High and 30 for Critical."),
            ("The right approver", "The risk owner decides Low and Moderate. The GRC leader "
             "decides High and Critical."),
            ("No self-approval", "The person who asked cannot approve."),
            ("It always ends", "The status is worked out each time it is viewed, so an acceptance "
             "cannot outlast its end date."),
        ),
        (
            ("The wrong person approves", "The API refuses it"),
            ("An exception with no end", "An end date within the limit is required"),
            ("No record of who agreed", "Each step goes into the tamper-evident audit log"),
        ),
        "No agent, on purpose. Accepting a risk is a business decision, and a named person must "
        "answer for it.",
        "Harborline's gap is High, so it can be accepted for up to 90 days, and only the GRC "
        "leader can approve.",
        "RiskGuard shows an expired acceptance as open again, but it does not send reminders.",
        ("riskguard/usecases/acceptance/requests.py", "riskguard/usecases/acceptance/decisions.py",
         "riskguard/guardrails/approval.py"),
    ),
)  # fmt: skip
