"""
findings.py
Turns the collected audit data into findings.
Every finding has the same four keys: {type, name, check, detail},
so each one becomes one row in the CSV and Excel can filter by any column.
"""
import datetime

today = datetime.date.today()
def credReportFindings(report, unusedDays, oldKeyDays):
    """Checks from the Credential Report: MFA off (check 1) and old/unused access keys (check 6)."""
    findings = []

    # Work out the cutoff dates once, before the loop (same for every user).
    # A date on or before a cutoff is too old. Older date = smaller.
    today = datetime.date.today()
    unusedKeyCutoff = today - datetime.timedelta(days=unusedDays)
    oldKeyCutoff = today - datetime.timedelta(days=oldKeyDays)

    for user in report:
        # Check 1: MFA off. Only users with a console password: no password = no
        # sign-in for MFA to protect. Report values are strings ("true"/"false"), not booleans.
        # Root is included on purpose, for visibility.
        if (user['mfa_active'] == 'false' and user['password_enabled'] == 'true'):
            findings.append({"type": "user","name": user["user"], "check":  "MFA_off", "detail" : "MFA is not active"})

        # Check 6: a user can have up to 2 access keys. range(1, 3) gives 1 and 2
        # (range(2) would give 0 and 1, and there's no key 0 column).
        for keyNumber in range(1,3):
            # Inactive keys can't be used, so skip them.
            if user[f'access_key_{keyNumber}_active'] == "true":
                # last_rotated = when the key was created or last changed.
                # Dates look like 2026-12-02T17:30:51Z: [:10] keeps the date part,
                # fromisoformat turns the string into a date so it can be compared.
                rotatedDate = datetime.date.fromisoformat(user[f'access_key_{keyNumber}_last_rotated'][:10])
                if rotatedDate <= oldKeyCutoff:
                    findings.append({"type": "user","name": user["user"], "check":  "Old_Key", "detail" : f"Access key {keyNumber} not rotated in {oldKeyDays}+ days"})

                # Check "N/A" BEFORE converting: fromisoformat("N/A") would crash.
                # Never-used keys are flagged right away (my choice): a credential
                # nobody uses is risk with no benefit, so no grace period.
                if user[f'access_key_{keyNumber}_last_used_date'] == "N/A":
                    findings.append({"type": "user","name": user["user"], "check":  "Key_Not_Used", "detail" : f"Access key {keyNumber} has never been used"})
                else:
                    lastUsedDate = datetime.date.fromisoformat(user[f'access_key_{keyNumber}_last_used_date'][:10])
                    if lastUsedDate <= unusedKeyCutoff:
                        findings.append({"type": "user","name": user["user"], "check":  "Key_Unused", "detail" : f"Access key {keyNumber} not used in {unusedDays}+ days"})

    return findings


def policyFindings(policies, adminName):
    """Checks from each user's policies: no group (2), inline (3), direct attach (4), admin (5).

    policies: {username: {'userManaged': [...], 'userInline': [...],
                          'groups': {groupName: {'managed': [...], 'inline': [...]}}}}
    adminName: the exact ARN of the admin policy (exact match, so
               AdministratorAccess-Amplify doesn't count).
    """
    findings = []
    # Groups already reported for an inline policy. A group shows up once per
    # member, so without this it would be flagged once per member. A set gives fast
    # "in" checks and no duplicates. (Checking "in findings" never matched: findings holds dicts.)
    reportedGroups = set()

    users = policies.items()  # (username, policy info) pairs
    for user in users:
        userName = user[0]
        userInfo = user[1]

        # Separate ifs (not elif): one user can trip several checks.

        # Check 2: not in any group.
        if userInfo["groups"] == {}:
            findings.append({"type": "user","name": userName, "check":  "No_group", "detail" : "Not in a group"})

        # Check 4: managed policies attached straight to the user instead of through a group.
        if userInfo['userManaged'] != []:
            # Check 5 (direct): look at EVERY attached policy, not just the first.
            for policy in userInfo['userManaged']:
                if policy['PolicyArn'] == adminName:
                    findings.append({"type": "user","name": userName, "check":  "Admin_Managed_Policy_On_User", "detail" : "User has admin access attached directly."})
            # After the loop, so it's added once per user, not once per policy.
            findings.append({"type": "user","name": userName, "check":  "Managed_Policy_On_User", "detail" : "User has at least 1 managed policy attached directly"})

        # Check 3 (user): inline policies written into the user.
        if userInfo['userInline'] != [] :
            findings.append({"type": "user","name": userName, "check":  "Inline_On_User", "detail" : "User has at least 1 inline policy attached directly"})

        for group in userInfo["groups"]:
            # Check 5 (through a group): flag each MEMBER, so the report shows who holds admin.
            # The detail names the group that gave it.
            for groupPolicy in userInfo["groups"][group]["managed"]:
                if groupPolicy['PolicyArn'] == adminName:
                    findings.append({"type": "user","name": userName, "check":  "User_In_Admin_Group", "detail" : f"User has admin access through group {group}"})

            # Check 3 (group): inline policy on a group, reported once per group.
            if userInfo["groups"][group]["inline"] != [] and group not in reportedGroups:
                findings.append({"type": "group","name": group, "check":  "Inline_On_Group", "detail" : "Group has an inline policy"})
                reportedGroups.add(group)

    return findings

def aaFindings(aaResults, serviceUnusedDays):
    """Check 7, from Access Advisor: services a user is allowed to use but hasn't used.

    aaResults: {username: Access Advisor response}, all pages already joined
               (generateReport handles IsTruncated/Marker).
    One summary finding per user (count + first 3 names), so an admin with
    hundreds of unused services is one row, not hundreds.
    """
    findings = []

    # Cutoff once, before the loop. Used on or before this date = unused.
    today = datetime.date.today()
    unusedServiceCutoff = today - datetime.timedelta(days=serviceUnusedDays)

    # Keys of aaResults are the usernames.
    for key in aaResults:
        unused = []

        # Access Advisor only lists services the user HAS permission for,
        # so an empty list (no permissions) adds nothing.
        for service in aaResults[key]['ServicesLastAccessed']:
            # Never-used services leave out 'LastAuthenticated' entirely,
            # so .get() returns None instead of a KeyError.
            if service.get('LastAuthenticated') == None:
                unused.append(service['ServiceName'])
            else:
                # Already a datetime with a timezone (tzutc), not a string:
                # .date() turns it into a plain date to compare with the cutoff.
                lastUsed = service['LastAuthenticated'].date()
                if lastUsed <= unusedServiceCutoff:
                    unused.append(service['ServiceName'])

        # Nothing unused: no finding for this user.
        if unused == []:
            continue
        else:
            # The tool flags for review; a person decides. Some services are
            # used rarely on purpose (disaster recovery, quarterly jobs).
            findings.append({"type": "user","name": key, "check":  "Service_Unused", "detail" : f"User has not used {len(unused)} services for {serviceUnusedDays}+ days. Here are a few: {', '.join(unused[:3])}"})
    return findings