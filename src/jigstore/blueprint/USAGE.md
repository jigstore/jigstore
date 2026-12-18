# blueprint

Terraform, CloudFormation or CDK for a ready pattern with secure defaults. Output is a
starting point: review it before you deploy.

`{"pattern":"sqs-with-dlq","name":"orders","target":"aws-cfn","params":{"max_receive":3}}`

Patterns: private-bucket, static-site, sqs-with-dlq, dynamodb-table, sns-sqs-fanout,
lambda-http-api, budget-alarm, github-oidc-deploy-role.
Call with `{}` to list each pattern's params. A missing or bad param lists that pattern's params.

name: lowercase letters, digits, single hyphens, 2 to 41 characters.
target: aws-terraform (default, `.tf`), aws-cfn (`.yaml` or `.json`) or aws-cdk (`.ts`, one
Stack class for aws-cdk-lib 2.200.0 or newer, save as lib/<name>-stack.ts). The file extension
picks the target when `target` is missing.
Code goes to a file (`-o stack.tf`); the MCP reply is the path plus three lines (cost, review).
Every file starts with a header: spec hash, cost flag (free, low, paid) and the defaults set.
encryption "cmk" adds a customer-managed key and raises the cost to low.

Example: `jigstore blueprint '{"pattern":"private-bucket","name":"assets"}' -o assets.tf`
