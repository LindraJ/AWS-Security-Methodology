"""
generateReport.py
Collects the raw IAM data the audit needs. This file only COLLECTS;
the findings file does the checking.
"""
import time
import csv


def credReport(session):
    """Generate the IAM Credential Report and return (rows, GeneratedTime): one dict per user, plus when AWS made the report."""
    iamConnection = session.client("iam")

    # Ask AWS to build the report. State starts as STARTED / INPROGRESS.
    # (AWS reuses a report for up to 4 hours, so it may already be COMPLETE.)
    generateCredReport = iamConnection.generate_credential_report()
    retries = 1

    # Keep asking until the report is ready or we run out of tries.
    # A while loop runs WHILE the condition is true, so this is the "stay" logic.
    while generateCredReport["State"] != "COMPLETE" and retries <= 3:
        time.sleep(120)
        generateCredReport = iamConnection.generate_credential_report()
        retries += 1

    # Check HOW the loop ended (by state, not by retries).
    if generateCredReport["State"] == "COMPLETE":
        credReport = iamConnection.get_credential_report()
        # Unpack the boxes: response -> Content (bytes) -> text -> lines -> rows
        rawCredReport = credReport["Content"]
        textCredReport = rawCredReport.decode("utf-8")
        credReportLines = textCredReport.splitlines()
        returnedCredReport = csv.DictReader(credReportLines)
        # Two values back (a tuple): the rows, and when AWS made the report.
        # list() so the rows can be looped more than once (DictReader is one-pass).
        # GeneratedTime matters because AWS reuses a report for up to 4 hours.
        return list(returnedCredReport), credReport["GeneratedTime"]
    else:
        print("Report not ready after 3 tries.")
        # Same shape as above (rows, time) so the caller can always unpack two values.
        return [], None


def accessAdvisorReport(session, arn, granularity):
    """Run Access Advisor for one user and return the full result (which services they used, and when)."""
    iamConnection = session.client("iam")
    retries = 1

    # Start the job ONCE. This returns a JobId, a ticket for checking on it later.
    # Note: root's ARN isn't supported, so the caller skips <root_account>.
    ticket = iamConnection.generate_service_last_accessed_details(
        Arn=arn,
        Granularity=granularity  # SERVICE_LEVEL or ACTION_LEVEL, set in config.json
    )

    # Check on the SAME job with the ticket (generate_X pairs with get_X).
    user = iamConnection.get_service_last_accessed_details(
        JobId=ticket["JobId"]
    )

    # Wait only while the job is still running, so COMPLETED and FAILED both exit.
    while user["JobStatus"] == "IN_PROGRESS" and retries <= 3:
        time.sleep(10)
        user = iamConnection.get_service_last_accessed_details(
            JobId=ticket["JobId"]
        )
        retries += 1
        
    

   
    # Every path returns a dict, so the caller always gets the same type.
    if user["JobStatus"] == "COMPLETED":
        # Results come back in pages. get_service_last_accessed_details has NO
        # paginator (can_paginate is False), so page by hand.
        # Marker = a bookmark: each response's Marker goes into the next call.
        # Without this, an admin's list stopped at the G's (162 found vs 379 real).
        pages = []
        pages.extend(user["ServicesLastAccessed"])  # save page 1 before user gets replaced
        while user['IsTruncated'] == True:          # True = more pages left
            user = iamConnection.get_service_last_accessed_details(
            JobId=ticket["JobId"],
            Marker=user["Marker"]                   # capital M (boto3 is case-sensitive)
            )
            pages.extend(user["ServicesLastAccessed"])  # extend, not append: one flat list
        # Put the full list back so findings gets one response with everything.
        user['ServicesLastAccessed'] = pages
        return user  # full response: keeps job dates as audit evidence
    elif user["JobStatus"] == "IN_PROGRESS":
        print('Your job status is still in progress after 3 tries. Try again later')
        return {}
    else:  # FAILED
        print(f"There seems to be an error. Error message {user['Error']['Message']}. Error code: {user['Error']['Code']}")
        return {}


def userPolicies(session, username):
    """
    Collect every policy that gives this user permissions:
      userManaged - managed policies attached directly to the user
      userInline  - inline policies written into the user
      groups      - each group the user is in, with its managed and inline policies
    """
    iamConnection = session.client("iam")
    allPolicies = {"userManaged": [], "userInline": [], "groups": {}}

    # Managed policies attached directly to the user (AWS managed or customer managed).
    # Paginator: fetches every page, in case there are more than fit in one response.
    attachedUserPolicies = iamConnection.get_paginator('list_attached_user_policies').paginate(
        UserName=username
    )
    for page in attachedUserPolicies:
        for policy in page['AttachedPolicies']:
            allPolicies["userManaged"].append(policy)  # each: PolicyName + PolicyArn

    # Inline policies live inside this one user. PolicyNames is already a list, so assign it (don't append).
    # TODO (V2): use a paginator here too.
    inlineUserPolicies = iamConnection.list_user_policies(
        UserName=username,
    )
    allPolicies["userInline"] = inlineUserPolicies['PolicyNames']

    # The user's groups. Empty means "user is in no groups" (a finding).
    groups = iamConnection.list_groups_for_user(
        UserName=username
    )

    # For each group, collect BOTH kinds of policies, so admin access
    # through a group isn't missed (the Nov 19 blind spot).
    for group in groups['Groups']:
        attachedGroupPolicies = iamConnection.list_attached_group_policies(
            GroupName=group['GroupName']
        )
        inlineGroupPolicies = iamConnection.list_group_policies(
            GroupName=group['GroupName']
        )
        allPolicies["groups"][group['GroupName']] = {
            "managed": attachedGroupPolicies['AttachedPolicies'],
            "inline": inlineGroupPolicies['PolicyNames']
        }

    return allPolicies