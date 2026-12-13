# FileBox

Register, log in and keep any file (up to 100 MB). Flask + DynamoDB + S3.

## 1. Run on your laptop (no AWS needed)

Open a terminal in this folder (Mac / Linux):

    python3 -m venv venv
    source venv/bin/activate
    pip install -r requirements.txt
    python app.py

Windows: use `py -m venv venv`, then `venv\Scripts\activate`, then the same last two commands.

Open http://localhost:8000. Data is saved in the `local_data` folder.

## 2. Run on AWS

First create these from your project document:

1. S3 bucket `filebox-user-files` (Block Public Access on).
2. DynamoDB tables: `FileBoxUsers` (key `userId`), `FileBoxDocuments`
   (keys `userId`, `documentId`), `FileBoxSessions` (key `sessionId`,
   TTL on `expiresAt`). All keys are type String.
3. IAM role `filebox-ec2-role`: add `deploy/iam-policy.json` (replace ACCOUNTID)
   and the managed policies `AmazonSSMManagedInstanceCore` and `CloudWatchAgentServerPolicy`.
4. VPC, NAT gateways and security groups.

Then:

5. Copy this folder to the master EC2 instance (for example, zip it, upload the zip
   to a bucket or use your own Git repository) and run
   `sudo bash deploy/setup.sh filebox-user-files`.
   The instance is private, so connect with Session Manager. To copy the zip through S3,
   allow the role to read that object and remove the permission afterwards.
6. Create the AMI, launch template, target group (health check `/health`),
   load balancer and Auto Scaling group.
7. In the bucket, open Permissions > CORS and paste `deploy/s3-cors.json`
   with your load balancer address (no slash at the end). Uploads fail without this.

If you set up HTTPS, change `COOKIE_SECURE=1` in `/etc/filebox.env`, change the CORS
origin to `https://`, and do this before creating the AMI (or make a new one).
On plain HTTP, use only test data: passwords are not encrypted on the way.

## 3. CloudWatch

The app writes one JSON line per event to `/var/log/filebox/app.log`. Configure the
CloudWatch agent to send it to the log group `/filebox/application`, then add
metric filters such as `{ $.event = "LOGIN_SUCCESS" }`.
Events: REGISTRATION, LOGIN_SUCCESS, LOGIN_FAILED, FILE_UPLOAD, FILE_DOWNLOAD,
FILE_DELETE, UPLOAD_FAILED, APPLICATION_ERROR.

## 4. Demo

1. Register, log in, upload a file.
2. Open Live status and refresh: the server ID should change between instances.
3. Terminate one instance. The site keeps working and a replacement starts.
4. Auto scaling: on each running instance (Session Manager) run
   `stress-ng --cpu 2 --timeout 600`. CPU rises and a new instance should start.
   This is an artificial CPU load, not real visitor traffic, so say so in your demo.

Delete the NAT gateways, load balancer, Auto Scaling group and instances afterwards
to stop charges.
