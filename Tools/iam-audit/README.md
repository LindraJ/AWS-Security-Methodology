
![IAM Audit Tool V1 diagram](docs/iam-audit-v1-diagram.webp)

# IAM Audit Tool (V1)
 
A read-only Python tool that scans an AWS account for common IAM misconfigurations and writes the findings to a dated CSV.
 
## Why it exists
 
Most AWS breaches start with identity problems: admin access handed out too widely, old access keys nobody rotates, users with no MFA, permissions nobody uses. This tool checks for a set of common IAM misconfigurations and reports them in one file, so a person can review and fix them.
 
The tool **flags**; a person **decides**. Some findings have good reasons behind them (a break-glass admin, a service used once a quarter).
 
## What it checks
 
| # | Check | Finding name(s) | Flags when |
|---|-------|-----------------|------------|
| 1 | MFA | `MFA_off` | A user has a console password and MFA is off |
| 2 | Group membership | `No_group` | A user is in no IAM groups |
| 3 | Inline policies | `Inline_On_User`, `Inline_On_Group` | A user or group has an inline policy (each group is reported once, not once per member) |
| 4 | Direct attachments | `Managed_Policy_On_User` | A managed policy is attached straight to a user instead of through a group |
| 5 | Admin access | `Admin_Managed_Policy_On_User`, `User_In_Admin_Group` | A user has `AdministratorAccess` attached directly or through a group (exact ARN match) |
| 6 | Access keys | `Old_Key`, `Key_Not_Used`, `Key_Unused` | An active key is older than the threshold, has never been used, or hasn't been used within the threshold |
| 7 | Unused services | `Service_Unused` | A user has permission for services they haven't used within the threshold (one summary row per user: count plus a few names) |
 
Thresholds live in `config.json` (defaults: old key 90 days, unused key 45 days, unused service 90 days).
 
## How it works
 
1. Signs in with an IAM Identity Center (SSO) profile.
2. Assumes a dedicated **read-only audit role** (`IAMAuditRole`). Every API call runs as that role.
3. Generates and reads the **IAM Credential Report** (passwords, MFA, access keys).
4. For each IAM user, gathers attached and inline policies, groups, and each group's policies.
5. Runs an **Access Advisor** (service last accessed) job per user, with manual pagination (this call has no boto3 paginator).
6. Runs the 7 checks and combines the findings into one list.
7. Writes `iamAudit<ReportTime>Z.csv` with columns `type, name, check, detail, reportTimeUTC`. The file is named by the Credential Report's generation time, so each new report makes a new file you can compare week to week.
 
### Files
 
| File | What it does |
|------|--------------|
| `connect.py` | Entry point: loads config, signs in, assumes the role, runs everything, writes the CSV |
| `generateReport.py` | Fetches data: Credential Report, Access Advisor, user and group policies |
| `findings.py` | The checks. Each function returns a list of findings (`{type, name, check, detail}`) |
| `test_findings.py` | Fake-data tests for the key checks (no AWS login needed) |
| `config.example.json` | Template for `config.json` with placeholders |
 
## Setup
 
1. **Python + virtual environment**
   ```
   python -m venv .venv
   .venv\Scripts\activate        # Windows
   pip install boto3
   ```
2. **Audit role.** Create an IAM role (for example `IAMAuditRole`) with a read-only policy that allows only these actions:
   - Credential Report: `iam:GenerateCredentialReport`, `iam:GetCredentialReport`
   - Access Advisor: `iam:GenerateServiceLastAccessedDetails`, `iam:GetServiceLastAccessedDetails`
   - Users and groups: `iam:ListUsers`, `iam:ListAttachedUserPolicies`, `iam:ListUserPolicies`, `iam:ListGroupsForUser`, `iam:ListAttachedGroupPolicies`, `iam:ListGroupPolicies`
 
   Its trust policy should allow only the identity that runs the tool to assume it.
3. **SSO profile.** `aws configure sso` and give the profile a name with no account ID in it.
4. **Config.** Copy `config.example.json` to `config.json` and fill in your profile name, role ARN and session name. `config.json` is gitignored. Never commit it.
 
## Running it
 
```
aws sso login --profile <your-profile>
python connect.py
```
 
The first run of the day can take 5 to 10 minutes (waiting on the Credential Report and one Access Advisor job per user).
 
Example output (made-up names):
 
```
type,name,check,detail,reportTimeUTC
user,alice,Key_Not_Used,Access key 1 has never been used,2026-01-01 12:00:00+00:00
user,bob,User_In_Admin_Group,User has admin access through group Admins,2026-01-01 12:00:00+00:00
group,Admins,Inline_On_Group,Group has an inline policy,2026-01-01 12:00:00+00:00
user,bob,Service_Unused,"User has not used 120 services for 90+ days. Here are a few: ...",2026-01-01 12:00:00+00:00
```
 
## Testing
 
- **Fake data:** `python test_findings.py` runs check 6 against made-up Credential Report rows (an old, unused key and a fresh one, across key 1 and key 2).
- **Live test (deliberately bad setup):** I created a test user with `AdministratorAccess` attached directly, a user with two access keys (one used, one never used), and a group with two members and an inline Deny-all policy. I wrote predictions first, then ran the tool:
  - Held: direct admin and direct managed policy flagged; the never-used key flagged; the used key quiet; the group's inline policy reported once for two members; MFA, key and group checks quiet where expected.
  - Missed: I predicted a huge unused-services count for the admin test user. It came back empty, and stayed empty after waiting 4+ hours. Access Advisor appears to count the group's explicit Deny, while check 5 only reads what's attached. See Limitations.
  - All test resources were deleted afterward.
 
## Limitations
 
- **Attached vs. effective permissions.** Check 5 reads what's attached and does not evaluate Deny statements, so it can flag admin access that a Deny has already cancelled. Check 7 (Access Advisor) appears to count Denies, so the two checks can disagree for the same user.
- **Exact-ARN admin check.** Only the AWS-managed `AdministratorAccess` ARN is matched. Admin-equivalent custom policies, inline policies granting `*:*`, and policies like `AdministratorAccess-Amplify` are not treated as admin.
- **Inline policy contents aren't read.** Only inline policy names are collected.
- **Root is included on purpose** in the Credential Report checks, for visibility. It's skipped for Access Advisor (not an IAM user).
- **No password, no MFA check.** Check 1 skips users without a console password (MFA guards console sign-in; access keys never hit MFA, which is why check 6 exists).
- **IAM Identity Center users are not covered.** They don't appear in the Credential Report.
- **Report caching.** AWS reuses a Credential Report for up to 4 hours, so recent changes may not show. The `reportTimeUTC` column says which report you're looking at. If no report is available, the time comes back empty and the file name is malformed.
- **Access Advisor gaps.** It covers management actions only (not data events like reading S3 objects), doesn't track `iam:PassRole`, can take up to 4 hours to reflect changes, and "no activity" can also mean tracking wasn't available. CloudTrail is the authoritative source.
- **Pagination.** Group membership and group policy calls aren't paginated yet (fine for small accounts).
- **Resource `"*"` in the audit role's policy.** Kept on purpose (read-only, and keeps the account ID out of the policy). Narrowing to `user/*` and `group/*` is a V2 item.
 
## Security notes
 
- The audit role is **read-only** and limited to the 10 actions above.
- `config.json`, `__pycache__/` and `*.csv` are gitignored. Findings CSVs contain real usernames and account gaps: **don't share them publicly**.
- Print only the fields you need when debugging. Raw API responses (Access Advisor, Credential Report) include ARNs with the account ID.
 
## What's next (V2 ideas)
 
- Run on a schedule with Lambda + EventBridge (watch the 15-minute Lambda limit; Access Advisor runs per user).
- A list of risky policy ARNs in config instead of one admin ARN.
- Read inline policy documents and flag `*:*`.
- Paginate the group calls.
- Check for public AMIs and S3 buckets with ACLs still enabled.
- Cover IAM Identity Center users.
 