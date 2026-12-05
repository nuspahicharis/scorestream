# CloudWatch logs, metrics and alarms

## What it is

**Amazon CloudWatch** is AWS's monitoring service. This project uses three of its parts:

- **Logs:** the output of the containers, stored in **log groups**.
- **Metrics:** numbers over time. The load balancer publishes some automatically, and a **metric filter** turns a log pattern into a metric of our own.
- **Alarms:** watch a metric and change state when it crosses a threshold. An alarm can notify an **SNS topic**, AWS's notification channel, which delivers to an email address.

Defined in `infra/logs.tf` and `infra/monitoring.tf`.

## Why

- Logs show what happened after someone goes looking. Alarms report that something is wrong without anyone looking.
- ECS sends container output to CloudWatch through the `awslogs` driver, so the application's output is available without installing anything.
- Without a retention setting, logs are kept forever and the cost grows, so both log groups expire after 7 days.
- The three alarms cover the main failure modes: no healthy targets, server errors returned to clients, and errors inside the application.

## Resources

| Terraform resource | Purpose |
|---|---|
| `aws_cloudwatch_log_group.app` | `/ecs/betting-demo/app`, application output, retention 7 days |
| `aws_cloudwatch_log_group.kafka` | `/ecs/betting-demo/kafka`, Kafka output, retention 7 days |
| `aws_sns_topic.alarms` | the notification channel for all alarms |
| `aws_sns_topic_subscription.email` | email delivery, created only when `alarm_email` is set (`count = 0` otherwise) |
| `aws_cloudwatch_metric_alarm.unhealthy_targets` | the load balancer reports at least one unhealthy target |
| `aws_cloudwatch_metric_alarm.target_5xx` | the application returned more than 5 server errors in 5 minutes |
| `aws_cloudwatch_log_metric_filter.app_errors` | counts log lines containing `ERROR` as the metric `AppErrorCount` |
| `aws_cloudwatch_metric_alarm.app_errors` | more than 5 `ERROR` lines in 5 minutes |

## Key settings

- **Unhealthy targets alarm:** metric `UnHealthyHostCount` (namespace `AWS/ApplicationELB`), statistic `Maximum`, period 60 seconds, 2 evaluation periods, threshold greater than 0. It needs two consecutive minutes with an unhealthy target before it fires, so a single blip does not alert.
- **5xx alarm:** metric `HTTPCode_Target_5XX_Count`, statistic `Sum`, period 300 seconds, threshold greater than 5. It counts errors produced by the application, not by the load balancer.
- **Log error alarm:** the metric filter uses the pattern `ERROR`, publishes `1` per matching line into the namespace `betting-demo`, with a default value of `0`. The alarm sums it over 300 seconds with a threshold greater than 5.
- **`treat_missing_data = "notBreaching"`** on all alarms: no data means no problem, which avoids false alarms when nothing is running.
- **Dimensions:** the ALB alarms identify the load balancer and target group with `arn_suffix`, the short form of the ARN that CloudWatch expects.
- **Email:** the subscription exists only when `TF_VAR_alarm_email` is set.

## How it connects to other resources

- The ECS task definitions (app and Kafka) point the `awslogs` driver at these log groups, with the stream prefixes `app` and `kafka`.
- The execution role's managed policy allows writing to CloudWatch Logs.
- The ALB and target group resources provide the dimensions for the two ALB alarms.
- All three alarms send their notification to the same SNS topic.

## What I learned

- A log group, a metric and an alarm are three separate things. Logs hold text, metrics hold numbers, and an alarm watches one metric.
- A metric filter bridges logs and metrics: it counts matching log lines and publishes the count as a metric that alarms can use.
- A metric filter only counts lines written after it exists. It does not look at old logs.
- Terraform cannot confirm an email subscription for you. AWS sends a confirmation email, and nothing is delivered until the link in it is clicked.
- Alarms start in the `Insufficient data` state and settle into `OK` after a few minutes of data.
- Missing data needs an explicit decision. Treating it as not breaching keeps a stopped environment quiet.
- Retention is a setting I have to choose. The default keeps logs forever.
- ARN suffixes are what CloudWatch uses to identify load balancers and target groups in dimensions.

## Cost

Log groups are charged for the data ingested and stored, which is small for a demo with 7-day retention. Each alarm and each custom metric has a small monthly charge, which is why there are only three alarms. SNS email notifications are very cheap at this volume. Everything is removed by `terraform destroy`.

## What production would change

- A CloudWatch dashboard with request count, latency, error rate and task CPU and memory.
- More alarms: latency percentiles, Kafka consumer lag, dead-letter topic growth, database CPU and connections, and storage.
- Structured JSON logging with a correlation ID per request, searchable with CloudWatch Logs Insights.
- Notifications routed to an on-call tool instead of one email address.
- Longer retention for audit-relevant logs, and an export to S3 for cheaper long-term storage.
- Distributed tracing across the API and the Kafka consumers.