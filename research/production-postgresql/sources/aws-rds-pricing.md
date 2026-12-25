Source: https://aws.amazon.com/rds/postgresql/pricing/
Title: Amazon RDS for PostgreSQL Pricing
Fetched: 2026-12-25T00:23:21.087Z

Amazon RDS for PostgreSQL

- [Overview](https://aws.amazon.com/rds/postgresql/)
- Engines

- [Features](https://aws.amazon.com/rds/features/)
- [Pricing](https://aws.amazon.com/rds/postgresql/pricing/)
- [Resources](https://aws.amazon.com/rds/postgresql/resources/)
- [FAQs](https://aws.amazon.com/rds/postgresql/faqs/)
- [Customers](https://aws.amazon.com/rds/postgresql/customers/)
- [Migrate with AWS DMS](https://aws.amazon.com/dms/)

# Amazon RDS for PostgreSQL pricing

Easy to manage relational databases optimized for total cost of ownership

[Get started with RDS for PostgreSQL](https://aws.amazon.com/rds/postgresql/resources/)

[Connect with an RDS specialist](https://aws.amazon.com/contact-us/sales-support-rds/)

Amazon RDS for PostgreSQL provides you with the flexibility to customize your databases for your needs including:

- Option to pay as you go with no upfront fees or minimum commitments with [On-Demand](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_OnDemandDBInstances) or [Reserved Instances](https://aws.amazon.com/rds/reserved-instances/) at a discounted rate. Pay only for what you use.
- Selection of [instance types](https://aws.amazon.com/rds/instance-types/) optimized to fit different relational database use cases.

New AWS customers can get started with [RDS for PostgreSQL for free](https://aws.amazon.com/rds/free/) as part of the AWS Free Tier, which includes 750 hours on a selection of Single-AZ instance databases, 20 GB of General Purpose SSD (gp2) storage, and 20 GB of storage for automated database backups each month for one year.

Your RDS for PostgreSQL usage may be eligible for Database Savings Plans, a flexible pricing model that offers savings in exchange for a commitment to a specific amount of usage (measured in $/hour) over a 1-year term. You can learn more about eligible usage on the [Database Savings Plans pricing page](https://aws.amazon.com/savingsplans/database-pricing/).

![legacy-website-channel_public_illustrations_Wallet icon with banknote in dark outline](https://d1.awsstatic.com/onedam/marketing-channels/website/aws/public/development/pricing/pricing/Page-Illo_PricingCalculator_Wallet_1x.050a5c9505d7810503634debee89e06749fae128.png)

## AWS Pricing Calculator for Amazon RDS for PostgreSQL

Calculate your Amazon RDS for PostgreSQL and architecture cost in a single estimate based on Region, instance type, deployment option, and more. [Create your custom estimate now »](https://calculator.aws/#/addService/RDSPostgreSQL)

## Highly available deployment options

### Multi-AZ deployment (one standby)

* * *

When you run your DB instance as a Multi-AZ deployment for enhanced data durability and availability, RDS for PostgreSQL provisions and maintains a standby in a different Availability Zone.

Multi-AZ will automatically failover in the event of a scheduled or unplanned outage.

Learn more about [Multi-AZ deployments](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZSingleStandby.html).

### Multi-AZ deployment (two readable standbys)

* * *

With Multi-AZ with two readable standbys, RDS for PostgreSQL provisions and maintains identical DB instances in three different Availability Zones for enhanced data durability and availability.

In the event of a planned or unplanned outage that affects the primary DB instance, RDS for PostgreSQL will perform an automatic failover to one of the standby DB instances. The two standby DB instances also serve read-only workloads.

Learn more about [Multi-AZ deployments with readable standby instances](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZ.html).

## On-Demand DB Instances costs

On-Demand database (DB) Instances let you pay for compute capacity by the hour your DB instance runs with no long-term commitments. This frees you from the costs and complexities of planning, purchasing, and maintaining hardware and transforms what are commonly large fixed costs into much smaller variable costs.

- **Single-AZ and [Multi-AZ](https://aws.amazon.com/rds/features/multi-az/) deployments:** Pricing is billed per DB instance-hour consumed from the time a DB instance is launched until it is stopped or deleted.
- **Partial DB instance-hours**: Following a billable status change, such as starting, creating, or modifying a DB instance class, partial DB instance hours are billed in one-second increments with a 10-minute minimum charge.

- **RDS for PostgreSQL**

Select to see details about RDS for PostgreSQL pricing options








  - Single-AZ Deployment


  - Multi-AZ Deployment (one standby)


  - Multi-AZ Deployment (two readable standbys)



  - Single-AZ Deployment


  - The pricing below applies to a DB instance deployed in a single Availability Zone.















    * * *



















    Region:

  - Multi-AZ Deployment (one standby)


  - To learn more about Multi-AZ, please refer to [highly available deployment options](https://aws.amazon.com/rds/postgresql/pricing/#Highly_available_deployment_options) section.

















    * * *



















    Region:

  - Multi-AZ Deployment (two readable standbys)


  - To learn more about Multi-AZ, please refer to [highly available deployment options](https://aws.amazon.com/rds/postgresql/pricing/#Highly_available_deployment_options) section.

















    * * *



















    Region:


#### T4g and T3 CPU Credits

Amazon RDS for PostgreSQL T4g and T3 DB instances run in [Unlimited mode,](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-unlimited-mode.html) which means that you will be charged if your average CPU utilization over a rolling 24-hour period exceeds the baseline of the instance. CPU Credits are charged at $0.075 per vCPU-Hour. The CPU Credit pricing is the same for all T4g and T3 instance sizes across all regions and is not covered by Reserved Instances.

### On-Demand Capacity Reservations costs

With On-Demand Capacity Reservations, you can reserve DB instance capacity in a specific Availability Zone for as long as you need, ensuring capacity is available to launch or scale your databases.

We recommend On-Demand Capacity Reservations for use cases like these:

- Business-critical events
- High-availability requirements
- Disaster recovery

On-Demand Capacity Reservations are charged at the equivalent On-Demand rate whether you run instances in the reserved capacity or not. When you use the reservation, you pay only for the instance at the On-Demand rate and nothing for the reservation. There are no upfront or additional charges. For any reserved capacity you don't use, you pay for the unused capacity at the On-Demand rate, which appears as unused reservation charges on your Amazon RDS bill. Additional information is available in [Amazon RDS On-Demand Capacity Reservations](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/capacity-reservations.html) documentation.

## Reserved Instances costs

Amazon RDS Reserved Instances (RIs) give you the option to reserve a DB instance for a one- or three-year term and in turn receive a significant discount compared to the On-Demand Instance pricing for the DB instance. Amazon RDS provides three RI payment options—No Upfront, Partial Upfront, All Upfront—which enable you to balance the amount you pay upfront with your effective hourly price.

Amazon RDS Reserved Instances provide size flexibility for the PostgreSQL database engine. With size flexibility, your RIs discounted rate will automatically apply to usage of any size in the same instance family (M5, T3, R5, etc.)

Please note that Reserved Instance prices don't cover storage or I/O costs. To learn more about features, payment options, and rules, please visit our [Reserved Instances](https://aws.amazon.com/rds/reserved-instances/) page.

You may designate database instances as Reserved Instances by calling to the Purchasing API or selecting the Reserved Instance option in the AWS console. When you designate a database instance as a Reserved Instance, you must designate a Region, instance type, and quantity for the applicable Reserved Instances. The Reserved Instances may only be used in the designated Region.

We may terminate the Reserved Instance pricing program at any time. In addition to being subject to Reserved Instance pricing, Reserved Instances are subject to all data transfer and other fees applicable under the [AWS Customer Agreement](https://aws.amazon.com/agreement/) or other agreement with us governing your use of our services.

- **RDS for PostgreSQL**

Select to see details about RDS for PostgreSQL pricing options








Amazon React Kit













## Reserved Instance Plans for Amazon RDS PostgreSQL



















**Select a location type and region**















Region





































































* * *

**Select a deployment option, term length and payment option for your Reserved Instances**















Deployment option



































































Term length



































































Payment options

























































































## Viewing 209 available instances































  - ...

| Instance name | RI upfront fee | RI monthly fees\* | RI effective hourly rate\*\* | Savings over On-Demand | On-Demand rate |
| --- | --- | --- | --- | --- | --- |
| db.t4g.micro | $49.00 | $4.09 | $0.011 | 30% | $0.0160 |
| db.t4g.small | $98.00 | $8.10 | $0.022 | 30% | $0.0320 |
| db.t4g.medium | $195.00 | $16.28 | $0.045 | 31% | $0.0650 |
| db.t4g.large | $390.00 | $32.56 | $0.089 | 31% | $0.1290 |
| db.t4g.xlarge | $781.00 | $65.04 | $0.178 | 31% | $0.2580 |
| db.t4g.2xlarge | $1,562.00 | $130.16 | $0.357 | 31% | $0.5170 |
| db.t3.micro | $54.00 | $4.53 | $0.012 | 31% | $0.0180 |
| db.t3.small | $108.00 | $8.98 | $0.025 | 32% | $0.0360 |
| db.t3.medium | $216.00 | $17.96 | $0.049 | 32% | $0.0720 |
| db.t3.large | $431.00 | $35.92 | $0.098 | 32% | $0.1450 |
| db.t3.xlarge | $863.00 | $71.91 | $0.197 | 32% | $0.2900 |
| db.t3.2xlarge | $1,725.00 | $143.74 | $0.394 | 32% | $0.5790 |
| db.m8g.large | $477.00 | $39.79 | $0.109 | 35% | $0.1680 |
| db.m8g.xlarge | $955.00 | $79.57 | $0.218 | 35% | $0.3360 |
| db.m8g.2xlarge | $1,914.00 | $159.51 | $0.437 | 35% | $0.6720 |
| db.m8g.4xlarge | $3,828.00 | $319.01 | $0.874 | 35% | $1.3440 |
| db.m8g.8xlarge | $7,652.00 | $637.66 | $1.747 | 35% | $2.6880 |
| db.m8g.12xlarge | $11,480.00 | $956.67 | $2.621 | 35% | $4.0320 |
| db.m8g.16xlarge | $15,304.00 | $1,275.31 | $3.494 | 35% | $5.3760 |
| db.m8g.24xlarge | $22,960.00 | $1,913.33 | $5.242 | 35% | $8.0640 |

### Calculation of RI monthly fees

\\* This is the average monthly payment over the course of the Reserved Instance term. For each month, the actual monthly payment will either equal the actual number of hours in that month multiplied by the hourly usage rate or it will equal the number of seconds used in that month multiplied by the hourly usage rate, and divided by 3600. The formula you use will depend on the RDS for PostgreSQL instance type you run.

The hourly usage rate is equivalent to the total average monthly payments over the term of the Reserved Instance divided by the total number of hours (based on a 365-day year) over the term of the Reserved Instance.

### Calculation of RI effective hourly rate

\\*\\* Effective hourly pricing helps you calculate the amount of money a Reserved Instance will save you over On-Demand pricing.

When you purchase a Reserved Instance, you are billed for every hour of the term you select, regardless of whether the instance is running. The effective hourly price shows the amortized hourly instance cost. This takes the total cost of the Reserved Instance over the entire term, including any upfront payment, and spreads it out over each hour of the Reserved Instance term.

## Database storage costs

- **General Purpose SSD storage costs**


Amazon RDS provides you the ability to select from 20 GiB to 64 TiB of associated General Purpose SSD storage capacity for your primary data set.











  - Single-AZ Deployment


  - Multi-AZ Deployment (one standby)


  - Multi-AZ Deployment (two readable standbys)



  - Single-AZ Deployment


  - * * *



















    Region:



























































































































    * * *



















    Region:

  - Multi-AZ Deployment (one standby)


  - * * *



















    Region:



























































































































    * * *



















    Region:

  - Multi-AZ Deployment (two readable standbys)


  - * * *



















    Region:


- **Provisioned IOPS SSD storage costs**


Provisioned IOPS (input/output operations per second) volumes are designed to meet the needs of your most I/O intensive workloads, particularly database workloads that require low I/O latency and consistent I/O throughput. With Provisioned IOPS volumes, you can scale from 1000 IOPS – 256,000 IOPS and 100 GiB to 64 TiB of storage. You will be charged for the IOPS and storage you provision.











  - Single-AZ Deployment


  - Multi-AZ Deployment (one standby)


  - Multi-AZ Deployment (two readable standbys)



  - Single-AZ Deployment


  - The pricing below applies to a DB Instance deployed in a Single Availability Zone.

















    * * *



















    Region:

  - Multi-AZ Deployment (one standby)


  - To learn more about Multi-AZ, please refer to [highly available deployment options](https://aws.amazon.com/rds/postgresql/pricing/#Highly_available_deployment_options) section.

















    * * *



















    Region:

  - Multi-AZ Deployment (two readable standbys)


  - To learn more about Multi-AZ, please refer to [highly available deployment options](https://aws.amazon.com/rds/postgresql/pricing/#Highly_available_deployment_options) section.















    * * *



















    Region:


### Dedicated Log Volume costs

A [Dedicated Log Volume](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIOPS.StorageTypes.html) is an additional storage volume specifically for database transaction logs that is separate from the volume containing the database tables, making transaction write logging more efficient and consistent. A Dedicated Log Volume is ideal for databases with large allocated storage, high I/O per second (IOPS) requirements, or latency sensitive workloads.

Dedicated Log Volumes are priced the same as a data volume with 1,000 GiB and 3,000 IOPS and by storage type. Dedicated Log Volumes are only supported in Provisioned IOPS storage. For example, in US East (N. Virginia), an io1 Dedicated Log Volume attached to a Single-AZ instance in RDS for PostgreSQL would cost $0.125 x 1024 GiB plus $0.10 x 3000 IOPS, or $428/month. If you were to run an io1 Dedicated Volume in the same AWS Region attached to Multi-AZ with one standby, it would cost you $0.25 x 1024 GiB plus $0.20 x 3000 IOPS, or $856/month.

To learn more about data volume pricing, see Provisioned IOPS SSD storage costs.

## Backup storage costs

## Snapshot export costs

The Amazon RDS snapshot export provides an automated method to export data within an Amazon RDS for PostgreSQL snapshot to [Amazon S3](https://aws.amazon.com/s3/) in Parquet format. The Parquet format is up to 2x faster to unload and consumes up to 6x less storage in Amazon S3 compared to text formats. You can analyze the exported data using AWS services such as [Amazon Athena](https://aws.amazon.com/athena/), [Amazon EMR](https://aws.amazon.com/emr/), and [Amazon SageMaker](https://aws.amazon.com/sagemaker/).

* * *

Region:

### Snapshot export pricing example

Suppose you have a 100GB snapshot and you use filtering to select a 10GB table from this snapshot to export to Amazon S3. To export this data, you would pay 100GB \* $0.013 per GB of snapshot size. Subsequent exports of data from the same snapshot are not incremental.

Additional charges apply for encrypting or decrypting data with [AWS Key Management Service](https://aws.amazon.com/kms/pricing/) (KMS). Find more about these charges on the [KMS pricing page](https://aws.amazon.com/kms/pricing/). Charges also apply for storing exported data in [Amazon S3](https://aws.amazon.com/s3/) and for PUT requests made against your S3 bucket. Find more about these charges on the [S3 pricing page](https://aws.amazon.com/s3/pricing/).

## Zero-ETL integration costs

The [Amazon RDS for PostgreSQL zero-ETL integration with Amazon Redshift](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/zero-etl.html) provides access to analytics capabilities on petabytes of transactional data by removing the need to build and manage complex data pipelines. Within seconds of the data being written to RDS for PostgreSQL, it is replicated to Amazon Redshift. You can apply data filtering to select databases and tables to replicate your data to Amazon Redshift. This allows you to tailor replication to your specific needs.

You pay for RDS for PostgreSQL and Amazon Redshift resources used to create and process the change data created as part of a zero-ETL integration. These resources include Amazon RDS snapshot export costs to seed and resynchronize your Amazon Redshift data warehouses, change data capture (CDC) data transfer costs for ongoing replication of data changes from source to target, regular RDS I/O and storage used to process change data, and regular Amazon Redshift storage and compute costs for the replicated data

* * *

Region:

### Zero-ETL integration costs pricing example

You have an RDS for PostgreSQL 15.0 database and an Amazon Redshift data warehouse running in the US East (N. Virginia) Region. This RDS for PostgreSQL DB instance currently uses 50 GB of General Purpose SSD (gp3) storage capacity that includes provisioned baseline IOPS and has automated backups enabled.

When you create a zero-ETL integration with Amazon Redshift for your RDS for PostgreSQL DB instance, a snapshot of the data (50 GB) is created and exported to seed an Amazon Redshift data warehouse. The next day, you change the primary key of a table in your RDS for PostgreSQL DB instance, which results in a resynchronization of the snapshot export to Amazon Redshift. Over the course of 30 days, the database processes 5 GB of data changes.

In this example, the cost to use RDS for PostgreSQL zero-ETL integration with Amazon Redshift in US East (N. Virginia) in the 30 days is 50 GB x ($0.01/GB) initial export plus 50 GB x ($0.01/GB) resynchronization costs plus 5 GB x ($2.00/GB) CDC data transfer, for a total of $11.00. In addition to these costs for the zero-ETL integration, you are responsible for charges from the normal use of Amazon RDS and Amazon Redshift to process the replicated data, such as I/O, storage, and compute costs.

## Amazon RDS Extended Support costs

[Amazon RDS Extended Support](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/extended-support.html) allows you to continue to use PostgreSQL major versions after the community end-of-life. During this time, AWS provides fixes for critical security issues and bugs through patch releases, giving you more time, up to three years, to upgrade to a new major version to help you meet your business requirements.

For provisioned instances on RDS for PostgreSQL, RDS Extended Support is priced per vCPU per hour. RDS Extended Support pricing is also dependent on the AWS Region and calendar date. Refer to [the Amazon RDS documentation](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-release-calendar.html#Release.Calendar) for calendar details.


- **RDS Extended Support pricing per hour**

Select to see details on Amazon RDS Extended Support costs








The RDS Extended Support price you are charged depends on the AWS Region, PostgreSQL version, and the number of calendar years since standard support expired for that version. To learn more about when year 1 and 2 or year 3 pricing begins for a specific PostgreSQL major version, go to [the Amazon RDS for PostgreSQL documentation](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-release-calendar.html#Release.Calendar).















* * *



















Region:























































































Partial hours are billed in one-second increments with a 10-minute minimum charge following a billable status change such as creating, starting, or modifying.


### RDS Extended Support pricing example

If you have an instance on RDS for PostgreSQL 12, this version reaches end of standard support on February 28, 2025. If you are deployed in US East (Ohio), you will be charged $0.100 per vCPU-hr between March 1, 2025 to February 28, 2027. Starting March 1, 2027, you will be charged $0.200 per vCPU-hr.

## Data transfer costs

The pricing below is based on data transferred “in” and “out” of Amazon RDS for PostgreSQL.

- **RDS for PostgreSQL**


Select to see details about RDS for PostgreSQL data transfer costs



















* * *



















Region:


Visit the main [Amazon RDS pricing page](https://aws.amazon.com/rds/pricing/) for additional transfer fees and terms.


## FAQs

- **How much does Amazon RDS for PostgreSQL cost?**






It is [free to try Amazon RDS for PostgreSQL](https://aws.amazon.com/rds/free/). Pay only for what you use with no minimum or set up fees. RDS for PostgreSQL costs will vary based on your needs. Use the [free AWS Pricing Calculator](https://calculator.aws/#/addService/RDSPostgreSQL) to view your options and help estimate costs.

- **For what time period will the AWS Free Tier for RDS for PostgreSQL be available to me?**






New AWS accounts receive 12 months of AWS Free Tier access. For more information, please see the [AWS Free Tier FAQs](https://aws.amazon.com/rds/free/) .

- **How am I billed when my RDS for PostgreSQL instance-hour usage exceeds the AWS Free Tier benefit?**






You are billed at standard RDS for PostgreSQL prices for instance hours beyond what the Amazon RDS Free Tier provides.

- **How do you calculate monthly cost for RDS for PostgreSQL?**






Monthly RDS for PostgreSQL costs are based on location as well as the following components:



  - DB instance hours – Based on the type (e.g. db.t3.micro, db.m4.large) of the RDS for PostgreSQL DB instance consumed. Following a billable status change, such as creating, starting, or modifying your RDS for PostgreSQL DB instance type, you will be billed based on partial DB instance hours. Amazon RDS for PostgreSQL supports [per-second billing](https://aws.amazon.com/about-aws/whats-new/2019/04/aws-rds-per-second-billing/) in which partial DB instance hours consumed are billed in one-second increments with a 10-minute minimum.
  - Storage (per GB per month) – [Storage capacity](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIOPS.StorageTypes.html) you have provisioned to your RDS for PostgreSQL DB instance. If you scale your provisioned storage capacity within the month, your bill will be pro-rated.
  - I/O requests per month – Total number of [storage I/O requests](https://aws.amazon.com/blogs/database/planning-i-o-in-amazon-aurora/) (for Amazon RDS magnetic storage and Amazon Aurora only).


     Provisioned IOPS per month – Provisioned IOPS rate, regardless of IOPS consumed (for Amazon RDS Provisioned IOPS SSD storage only).
  - Backup storage – Automated database backups and any customer-initiated database snapshot storage. Taking additional database snapshots increases the backup storage or increasing your backup retention period increases the backup storage consumed by your RDS for PostgreSQL database.
  - Data transfer – [Internet data transfer in and out of your RDS for PostgreSQL DB instance](https://aws.amazon.com/blogs/architecture/overview-of-data-transfer-costs-for-common-architectures/).

Calculate what your RDS for PostgreSQL monthly costs would be with the [AWS Pricing Calculator](https://calculator.aws/#/addService/RDSPostgreSQL).

- **When does billing of my RDS for PostgreSQL DB instances begin and end?**






Billing commences for your RDS for PostgreSQL DB instance as soon as the DB instance is available and is billed for each hour it is running in an available state. Billing continues until the RDS for PostgreSQL DB instance terminates, which would occur when upon deletion or in the event of an instance failure.



Partial DB instance hours consumed are billed in one-second increments with a 10-minute minimum charge (following a billable status change, such as creating, starting, or modifying the DB instance type).

- **How do I stop RDS for PostgreSQL billing?**






To stop all RDS for PostgreSQL related account charges, you must delete all your RDS for PostgreSQL DB instances and snapshots. By only stopping a RDS for PostgreSQL DB instance, you stop billing for additional instance hours, but you will still incur storage costs.

- **How will I be billed for a stopped RDS for PostgreSQL DB instance?**






While your RDS for PostgreSQL database instance is stopped, you are charged for provisioned storage (including Provisioned IOPS) and backup storage (including manual snapshots and automated backups within your specified retention window), but not for RDS for PostgreSQL DB instance hours.

- **How can I reduce my RDS for PostgreSQL costs?**






There are multiple ways to reduce your RDS for PostgreSQL costs. One way is to rightsize your RDS for PostgreSQL databases for your needs. With fully managed features like auto-scaling, you do not need to over provision for high availability.



To further save costs, you can purchase Reserved Instances, which allow you to reserve a RDS for PostgreSQL database instance for a one- or three- year term at a significant discount versus On-Demand Instance pricing.

- **Does RDS for PostgreSQL prices include taxes?**






Unless otherwise noted, our RDS for PostgreSQL prices are exclusive of applicable taxes and duties, including VAT and applicable sales tax. For customers with a Japanese billing address, the use of AWS services is subject to [Japanese Consumption Tax](https://aws.amazon.com/c-tax-faqs/).

- **How do I purchase and create Reserved Instances for RDS for PostgreSQL?**






Purchase Reserved Instances in the **Reserved Instance** section of the AWS Management Console for Amazon RDS. Another option is that you can use the [Amazon RDS API](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/ProgrammingGuide.html) or the [AWS Command Line Interface](https://aws.amazon.com/cli/) to list the reservations available for purchase and then purchase a RDS for PostgreSQL DB instance reservation.



Once you have purchased a Reserved Instance, using a Reserved Instance is the same as using an On-Demand DB Instance. Launch a RDS for PostgreSQL DB instance using the same instance type and Region for which you made the reservation. As long as your reservation purchase is active, RDS for PostgreSQL will apply the reduced hourly rate for which you are eligible to the new DB instance.

- **How many Reserved Instances can I purchase?**






You can purchase up to 40 Reserved Instances. If you wish to run more than 40 DB instances, please complete the [Amazon RDS DB Instance request form](https://aws.amazon.com/contact-us/request-to-increase-the-amazon-rds-db-instance-limit/).

- **How do the Reserved Instance payment options impact my RDS for PostgreSQL bill?**






The RDS for PostgreSQL operations for creating, modifying, and deleting DB instances do not distinguish between Reserved Instances (RIs) and On-Demand Instances. When computing your bill, our system automatically applies your reservation(s) such that all eligible RDS for PostgreSQL DB instances are charged at the lower hourly reserved DB instance rate.



When you purchase an RI under the All-Upfront payment option, you pay for the entire term of the RI in one upfront payment.



By choosing the No Upfront option you can choose to pay nothing upfront. The entire value of the No Upfront RI is spread across every hour in the term and you will be billed for every hour in the term, regardless of usage.



The Partial Upfront payment option is a hybrid of the All Upfront and No Upfront options. You make a small upfront payment, and you are billed a low hourly rate for every hour in the term regardless of usage.

- **Can I modify my Reserved Instance terms after purchasing?**






No, modifications of RI terms cannot be made in RDS for PostgreSQL after purchasing. You cannot change Region, DB engine, DB edition, DB instance class, deployment type, or term length after you purchase your RIs. See more details on the [Reserved Instance page](https://aws.amazon.com/rds/reserved-instances/).

- **Can I use Amazon RDS Extended Support with any minor version?**






No, you must be on the latest engine minor to receive [RDS Extended Support](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/extended-support.html) on your database.

- **How can I estimate my RDS Extended Support charges?**






You can estimate your Extended Support charges using the [AWS Pricing Calculator](https://calculator.aws/#/addService/RDSPostgreSQL). Amazon RDS Extended Support charges depend on three factors: 1. number of vCPUs running on the instance, 2. AWS Region, and 3. number of years past end of standard support. To estimate your charges, [determine the number of vCPUs on your instance](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.DBInstanceClass.html#Concepts.DBInstanceClass.Summary.) and the appropriate calendar year pricing for your engine version. If your version is within the year 1 or 2 pricing, you will be charged **#vCPUs x year 1 and 2 pricing per hour of usage for your chosen Region**. If your PostgreSQL version is on year 3 pricing, you will be charged **#vCPUs x year 3 pricing per hour of usage for your chosen Region**.

- **When does Amazon RDS start charging for RDS Extended Support?**






You will begin to receive charges for Amazon RDS Extended Support the day after the PostgreSQL major version end of standard support date. This will be in addition to the instance, storage, backup, and/or data transfer charges incurred for the life of the instance.

- **When do I stop receiving charges for RDS Extended Support?**






Upgrading your instance to a newer engine version that’s available in standard support will prevent your instance from being charged RDS Extended Support pricing. RDS Extended Support charges automatically stop when you shut down or delete an instance that is running a major engine version beyond its end of standard support date.

- **Do I have to pay for RDS Extended Support on my DB snapshots?**






No, you will not be charged RDS Extended Support pricing on DB snapshots. However, when you restore a DB snapshot to a new DB instance after the end of standard support, you will be charged RDS Extended Support pricing for that instance.

- **Will I be charged for Amazon RDS Read Replicas when using RDS Extended Support?**






Yes, you will be charged for any Amazon RDS Read Replicas when using RDS Extended Support if they are running a major version that is past its end of standard support date.

- **Will I be charged for Multi-AZ when using RDS Extended Support?**






Yes, you will be charged for all instances in a Multi-AZ deployment when using RDS Extended Support if your primary is running on a major version that is past its end of standard support date. If you are running on Multi-AZ with one standby, you will be charged for RDS Extended Support on both your primary and standby instances. If you are running on Multi-AZ with two readable standbys, you will be charged for RDS Extended Support on both your primary and your two readable standby instances.

- **There are two different RDS Extended Support prices listed for each engine version. How do I know which of those I’m being charged?**






The RDS Extended Support price you are charged depends on the AWS Region, engine version, and the number of calendar years since standard support expired for that version. You will be charged year 1 and year 2 pricing in your chosen Region per vCPU-hr for the first two years after the end of standard support. For year 3, you will be charged year 3 pricing for your chosen Region per vCPU-hr starting on the first day of the third year.

- **How can I avoid being charged for RDS Extended Support?**






We recommend upgrading your instance as early as possible to a major engine version that is within its standard support term. This will help avoid incurring RDS Extended Support charges.

- **Do Reserved Instance discounts apply to RDS Extended Support?**






No, RDS Extended Support charges are independent of instance charges. Therefore, Reserved Instance discounts are not applicable to RDS Extended Support charges.

- **If I create a new instance on a major version engine after it reaches end of standard support, will I be charged for RDS Extended Support?**






Yes, if you create an instance or restore a DB snapshot to an instance running on a version that has reached its end of standard support date, you will be charged for RDS Extended Support pricing in addition to the instance, storage, backup, and data transfer charges.


## Next steps

[Resources\
\
**Learn with hands-on training**\
\
Get started with RDS](https://aws.amazon.com/rds/postgresql/resources/)

[Documentation\
\
**Dive deep on RDS for PostgreSQL**\
\
Read the documentation](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_PostgreSQL)

[Free tier\
\
**Sign up for a free account**\
\
Try for free](https://signin.aws.amazon.com/signup?request_type=builderId)

[Console\
\
**Start building in the console**\
\
Sign in](https://console.aws.amazon.com/rds)