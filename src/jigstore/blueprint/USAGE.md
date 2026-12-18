# blueprint

Terraform, CloudFormation or CDK for a ready AWS pattern with secure defaults. Output is a
starting point: review it before you deploy. AWS partition `aws` only.

`{"pattern":"sqs-with-dlq","name":"orders","target":"aws-cfn","params":{"max_receive":3}}`

Patterns: private-bucket, static-site, sqs-with-dlq, dynamodb-table, sns-sqs-fanout,
lambda-http-api, budget-alarm, github-oidc-deploy-role, vpc-private-subnets, rds-postgres,
ecs-fargate-service, cloudtrail-baseline.
`{}` lists them. `{"pattern":"<name>"}` lists that pattern's params.

name: lowercase letters, digits, single hyphens, 2 to 41 characters.
target: aws-terraform (default, `.tf`), aws-cfn (`.yaml`, `.json`) or aws-cdk (`.ts`, aws-cdk-lib
2.200.0 or newer, save as lib/<name>-stack.ts). The file extension picks the target.
Code goes to a file (`-o stack.tf`). The reply is the path plus three lines: what, cost, review.
The cost flag is free, low or paid. Paid reads `COST: paid` with its drivers, in the file too.

Example: `jigstore blueprint '{"pattern":"private-bucket","name":"assets"}' -o assets.tf`
