def credReportFindings(report):
    findings = []
    for user in report:
        if (user['mfa_active'] == 'false' and user['password_enabled'] == 'true'):
            findings.append({"user": user["user"], "check":  "MFA_off", "detail" : "MFA is not active"})
            
    return findings

def policyFindings(policies):
    findings = []
    users = policies.items()
    for user in users:
        if user[1]["groups"] == {}:
            findings.append({"user": user[0], "check":  "No_group", "detail" : "Not in a group"})
    return findings         