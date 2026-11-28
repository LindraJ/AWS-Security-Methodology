import time
import csv


def credReport(session):
    
    iamConnection = session.client("iam")
    generateCredReport = iamConnection.generate_credential_report()
    retries = 1
    

    while generateCredReport["State"] != "COMPLETE" and retries <= 3:
        time.sleep(120)
        generateCredReport = iamConnection.generate_credential_report()
        retries += 1

    if generateCredReport["State"] == "COMPLETE":
        credReport = iamConnection.get_credential_report()
        rawCredReport = credReport["Content"]
        textCredReport = rawCredReport.decode("utf-8")
        credReportLines = textCredReport.splitlines()
        returnedCredReport = csv.DictReader(credReportLines)
        return list(returnedCredReport)
    else:
        print("Report not ready after 3 tries.")
        return[]
    
def accessAdvisorReport(session, arn, granularity):
    iamConnection = session.client("iam")
    retries = 1
    ticket = iamConnection.generate_service_last_accessed_details(
    Arn=arn,
    Granularity= granularity
    )
    user = iamConnection.get_service_last_accessed_details(
        JobId= ticket["JobId"]
    )
    
    
    while(user["JobStatus"] == "IN_PROGRESS" and retries <= 3):
        time.sleep(10)
        user = iamConnection.get_service_last_accessed_details(
                JobId= ticket["JobId"]
            )
        retries += 1
    
    if user["JobStatus"] == "COMPLETED":
        return user
    elif user["JobStatus"] == "IN_PROGRESS":
        print (f'Your job status is still in progress after 3 tries. Try again later')
        return {}
    else:
        print (f"There seems to be an error. Error message {user['Error']['Message']}. Error code: {user['Error']['Code']}" ) 
        return {}