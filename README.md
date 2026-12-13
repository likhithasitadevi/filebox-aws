# FileBox: file storage website on AWS

A website where users register, log in and keep their files. It was deployed behind an
Application Load Balancer with EC2 Auto Scaling in the Hyderabad region (ap-south-2).
The AWS resources have since been deleted to avoid charges.

## Features
- Register, log in and log out (passwords are stored hashed)
- Upload any file type up to 100 MB, search, download and delete
- Profile page and a Live Status page showing which server answered

## Architecture
```mermaid
flowchart TD
    U[User] --> ALB[Application Load Balancer]
    ALB --> A[EC2: NGINX + Flask]
    ALB --> B[EC2: NGINX + Flask]
    ASG[Auto Scaling group] -.manages.-> A
    ASG -.manages.-> B
    A --> D[(DynamoDB)]
    B --> D
    A --> S[(S3)]
    B --> S
    U -.upload and download.-> S
    CW[CloudWatch alarm] --> SNS[SNS email]
    CW --> ASG
```

## Services used
VPC, EC2, AMI, Launch Template, Application Load Balancer, Auto Scaling, S3,
DynamoDB, IAM, Systems Manager, CloudWatch, SNS

## Screenshots

### Website
![Login](screenshots/website-login.png)
![My files](screenshots/website-files.png)
![Live status](screenshots/live-status.png)

### AWS infrastructure
![VPC map](screenshots/vpc-map.png)
![Load balancer](screenshots/load-balancer.png)
![Healthy targets](screenshots/targets-healthy.png)
![Launch template](screenshots/template.png)

### Monitoring and alerts
![Alarm](screenshots/alarm-in-alarm.png)
![Alert email](screenshots/sns-email.png)

## Run locally
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python app.py
```
Open http://localhost:8000. AWS setup steps are in [docs/SETUP.md](docs/SETUP.md).

## What I learned
- Keeping servers in private subnets behind a load balancer
- Giving EC2 access through an IAM role instead of access keys
- Checking the metric graph before choosing an alarm threshold

## Limitations
- HTTP only (no domain or certificate), so it was used with test data
- One NAT gateway, so outbound access depended on one Availability Zone
- The test alarm watched a single server's CPU, with a 40% threshold
- Auto Scaling was configured, but no screenshot of a scale-out was captured
- No scale-in policy or CloudWatch dashboard
