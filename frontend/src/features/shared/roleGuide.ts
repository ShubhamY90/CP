import type { UserRole } from "../../api/auth";

/** The four demo logins (created by backend/scripts/seed_demo_accounts.py) and what each one is for. */
export interface RoleGuide {
  role: UserRole; title: string; email: string; password: string; icon: string; job: string; does: string[];
  steps: { title: string; body: string; to?: string; cta?: string }[];
}

export const ROLE_GUIDES: RoleGuide[] = [
  {
    role: "insurer", title: "Insurer", icon: "🛰️", email: "insurer@paratrust.dev", password: "Insurer@1234",
    job: "Runs the agents and recommends claims.",
    does: ["Ask the agents about a weather event and watch them work live", "Check the plan, cited rules and hallucination checks", "Send checked claims to the review queue"],
    steps: [
      { title: "Your job: investigate and recommend", body: "You give ClaimPilot a business request in plain English. The agents plan the steps, call the weather and sensor tools, read the scheme rules and size each claim with the claim engine. You decide what happens next." },
      { title: "Ask the agents, live", body: "In the Command Centre, press “Ask the agents (live)” and type a request such as “Heavy rain hit Nagpur today. Which insured farms qualify?”. Each agent card lights up as it works, and the affected farms light up on the map.", to: "/insurer/command?live=1", cta: "Open the live Command Centre" },
      { title: "Check the reasoning", body: "Ask ClaimPilot shows the full record of a run: the plan, every tool call with its timing, the cited rule passages and the grounding checks that catch invented numbers.", to: "/insurer/assistant", cta: "Open Ask ClaimPilot" },
      { title: "You are the human in the loop", body: "The run pauses at the human gate. Press Confirm to send the checked proposals to the claims queue. You can't approve a claim you queued yourself, and claims of ₹50,000 or more need two different approvers." },
      { title: "Let the chat drive the site", body: "The chat bubble in the corner can open pages, filter claims (“show claims on hold”), search farmers or put a claim on hold. It asks you to confirm anything that changes a claim, and it never approves or pays." },
    ],
  },
  {
    role: "admin", title: "Admin", icon: "🛡️", email: "admin@paratrust.dev", password: "Admin@1234",
    job: "The second reviewer: approves and releases payments.",
    does: ["Approve claims an insurer queued (the four-eyes rule)", "Release simulated payments and check reconciliation", "Everything an insurer can do, plus the Admin panel"],
    steps: [
      { title: "Your job: the second pair of eyes", body: "An insurer recommends; you check and approve. The person who queued a claim can never approve it, so every payout has two different people behind it." },
      { title: "Approve waiting claims", body: "Open the claims waiting for approval. Each one shows the engine's calculation and the agents' explanation. Approve, hold or reject with a reason. A large claim (₹50,000 or more) needs one more approver after you.", to: "/insurer/claims?status=AWAITING_APPROVAL", cta: "Open claims awaiting approval" },
      { title: "Release payments", body: "Approved claims can be paid (simulated). The badge at the top shows whether every payment reconciles.", to: "/insurer/claims?status=APPROVED", cta: "Open approved claims" },
      { title: "Admin panel", body: "The Admin panel links every tool. Roles are Firebase custom claims set on the server (backend/scripts/set_role.py), so nobody can give themselves a role from the browser.", to: "/admin", cta: "Open the Admin panel" },
    ],
  },
  {
    role: "auditor", title: "Auditor", icon: "📋", email: "auditor@paratrust.dev", password: "Auditor@1234",
    job: "Checks every decision. Read-only.",
    does: ["Read the audit trail of every claim decision and payment", "Inspect every agent run and its trace", "Can't change anything"],
    steps: [
      { title: "Your job: check, never change", body: "You can see everything and change nothing. Every claim decision, payment and agent run is recorded with who did it, when and why." },
      { title: "The audit trail", body: "The Audit log lists every status change and payment. Open the Agent runs tab to see each investigation's plan, tool calls and checks.", to: "/auditor/audit", cta: "Open the Audit log" },
      { title: "Claims and farmers, read-only", body: "You can open any claim or farmer to check it against the audit trail. The decision buttons are hidden for you.", to: "/insurer/claims", cta: "Open claims" },
    ],
  },
  {
    role: "farmer", title: "Farmer", icon: "🌾", email: "farmer@paratrust.dev", password: "Farmer@1234",
    job: "Registers farms and follows their claims.",
    does: ["Register a farm and see its policy", "Follow each claim step by step, and challenge it", "Ask the chat about the scheme rules"],
    steps: [
      { title: "Your job: register and follow", body: "Register your farm, and your insurer issues the policy. When rainfall crosses your policy's trigger, a claim is worked out for you automatically." },
      { title: "Your farms, map and policy", body: "My Farms has tabs for the farm list, the map and your policy.", to: "/farmer/farms", cta: "Open My Farms" },
      { title: "Your claims", body: "Each claim shows where it is, why it got its amount and what happens next. If you disagree, you can challenge it.", to: "/farmer/claims", cta: "Open my claims" },
      { title: "Ask in the chat", body: "The chat bubble answers questions about RWBCIS and PMFBY, quoting the documents. It can also open pages for you, for example “open my bank details”." },
    ],
  },
];

export const guideFor = (role?: UserRole | null) => ROLE_GUIDES.find((g) => g.role === role) ?? null;

/** Demo logins show in development, or when the build sets VITE_SHOW_DEMO_LOGINS=true (a demo deployment). */
export const SHOW_DEMO_LOGINS = import.meta.env.DEV || import.meta.env.VITE_SHOW_DEMO_LOGINS === "true";
