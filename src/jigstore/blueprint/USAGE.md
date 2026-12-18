# blueprint

Beta. Terraform, CloudFormation, CDK or Bicep with secure defaults. A starting point: review before you
deploy. AWS partition `aws` only.

`{"pattern":"sqs-with-dlq","name":"orders","target":"aws-cfn","params":{"max_receive":3}}`

Patterns: private-bucket, static-site, sqs-with-dlq, dynamodb-table, sns-sqs-fanout,
lambda-http-api, budget-alarm, github-oidc-deploy-role, vpc-private-subnets, rds-postgres,
ecs-fargate-service, cloudtrail-baseline. `{}` lists them. `{"pattern":"<name>"}` lists params.

Bucket and queue on any cloud: `{"resources":[{"kind":"bucket","name":"assets"}],"target":"azure-bicep",
"params":{"resource_group":"rg","location":"westeurope"}}`. `{"resources":[]}` lists params.

name: lowercase letters, digits, single hyphens, 2 to 41 characters.
target: aws-terraform (default, `.tf`), aws-cfn (`.yaml`, `.json`), aws-cdk (`.ts`, 2.200.0 or newer), azure-bicep
(`.bicep`), azure-terraform or gcp-terraform (`.tf`). The target decides, not the extension.
Code goes to a file (`-o stack.tf`). The reply is the path plus what, cost, review. Cost is
free, low or paid; paid reads `COST: paid` with its drivers.
