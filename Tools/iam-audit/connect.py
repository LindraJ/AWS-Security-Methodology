"""
connect.py
Loads the config, signs in as the read-only audit role, and (when run directly)
collects the audit data: Credential Report, Access Advisor, and policies per user.
"""
import boto3
import json
import generateReport, findings # TODO: move the main flow into main.py so connect.py only connects
import csv

def configSettings():
    """Read config.json once and return it as a dictionary."""
    # config.json holds personal values (profile, role ARN) and stays out of
    # GitHub through .gitignore. config.example.json is the public copy.
    with open("config.json") as f:
        config = json.load(f)
    return config


def getRoleSession(profile, arn, nameSession):
    """Sign in with SSO, assume the audit role, and return a session that acts AS that role."""

    # 1. Sign in as the SSO identity. An explicit Session means WE choose the identity,
    #    instead of boto3 guessing from defaults.
    session = boto3.Session(profile_name=profile)
    sts = session.client("sts")

    # 2. Ask STS to assume the audit role. RoleSessionName is a name tag
    #    that shows up in CloudTrail (who was using the role).
    response = sts.assume_role(RoleArn=arn, RoleSessionName=nameSession)

    # 3. Put on the role's badge: a new session made from the temporary credentials.
    #    Assuming a role SWAPS permissions (it doesn't add them), so everything
    #    made from roleSession is read-only, like the role.
    #    Never print these credentials.
    creds = response["Credentials"]
    roleSession = boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
    )
    # Credentials expire (about 1 hour); call this function again for fresh ones.
    return roleSession


if __name__ == "__main__":
    # Runs only when this file is run directly, not when it's imported.

    # Load the config once, at the top, and pass values down.
    config = configSettings()

    allPolicies = {}  # username -> that user's policies (from userPolicies)

    myProfile = config["connection"]["profileName"]
    roleARN = config["connection"]["roleArn"]
    sessionName = config["connection"]["sessionName"]
    adminName = config["adminARNPolicy"]  # exact ARN of the admin policy (exact match, so Amplify's doesn't count)
    # Check 6 thresholds, kept in config so they can change without touching code.
    # Set both to 0 to test: every active key then counts as old and unused.
    unusedDays = config["filter"]["daysUnused"]        # key not used in this many days -> Key_Unused
    oldKeyDays = config["filter"]["daysToBeOldKey"]    # key not rotated in this many days -> Old_Key
    serviceUnusedDays = config["filter"]["daysServiceUnused"]  # service not used in this many days -> Service_Unused
    
    
    # Sign in and become the read-only audit role.
    roleSession = getRoleSession(myProfile, roleARN, sessionName)
    identity = roleSession.client("sts").get_caller_identity()

       # Collect the Credential Report: one row per user, including <root_account>,
    # plus the time AWS generated it (used to name and date the CSV).
    rows, generatedTime = generateReport.credReport(roleSession)

    # Access Advisor per user: which services they actually used.
    aaResults = {}  # username -> Access Advisor result
    for row in rows:
        # Access Advisor rejects the root ARN (InvalidInput), so skip root.
        # Root is still covered by the Credential Report columns.
        if row["user"] == "<root_account>":
            continue
        else:
            aa = generateReport.accessAdvisorReport(roleSession, row["arn"], config["accessAdvisor"]["granularity"])
            aaResults[row["user"]] = aa

    # Policies per user: direct managed/inline, plus each group's managed/inline.
    # Note: the user list comes from aaResults; looping over rows (skipping root)
    # would keep this independent of Access Advisor. Fix when building main.py.
    for user, aa in aaResults.items():
        allPolicies[user] = generateReport.userPolicies(roleSession, user)
        
    
    
    # Run the checks. Each function returns a flat list of findings,
    # every finding the same shape: {type, name, check, detail}.
    # Variables aren't named "findings": that would replace the findings module.
    credReportFindings = findings.credReportFindings(rows, unusedDays, oldKeyDays)  # checks 1 and 6
    policyFindings = findings.policyFindings(allPolicies, adminName)                # checks 2 to 5
    aaFindings = findings.aaFindings(aaResults, serviceUnusedDays)                  # check 7
    # + makes one new flat list (extend would change the first list in place and return None).
    # This combined list becomes the CSV in Stage 6.
    extendedFindings = credReportFindings + policyFindings + aaFindings
    
    
    # Stage 6: write every finding to a dated CSV.
    # The file is named after the report's GeneratedTime (UTC), so each new report
    # gets its own file and runs can be compared week to week.
    # Windows doesn't allow ':' in file names, so swap ':' for '_' and the space
    # for 'T' (ISO style), drop the '+00:00', and mark UTC with 'Z'.
    generatedTime = str(generatedTime)
    newGeneratedTime = generatedTime.replace(":","_")
    newGeneratedTime = newGeneratedTime.replace(" ","T")

    # .csv matters for more than Excel: *.csv in .gitignore keeps findings
    # (real usernames and gaps) out of GitHub.
    # newline='' lets the csv module handle line endings; without it, Windows
    # doubles them and Excel shows a blank row between findings.
    with open(f'iamAudit{newGeneratedTime[:-6]}Z.csv', 'w', newline='') as csvfile:
        # Column names. The four finding keys, plus the report time.
        fieldnames = ['type', 'name', 'check', 'detail', 'reportTimeUTC']
        # restval fills any column a finding doesn't have (reportTimeUTC),
        # so every row carries the report time and stays dated if runs get combined.
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames, restval=generatedTime)
        writer.writeheader()                # first row: the column names
        writer.writerows(extendedFindings)  # one row per finding
    
    
    