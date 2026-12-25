Source: https://cloud.google.com/sql/docs/pricing-examples
Title: Cloud SQL pricing | Google Cloud
Fetched: 2026-12-25T00:23:38.901Z

## Cloud SQL pricing

You can create an account to evaluate how Cloud SQL performs in real-world scenarios. New customers also get $300 in free credits to spend on Cloud SQL to run, test, and deploy workloads. You won't be charged until you upgrade.

Sign up to [try Cloud SQL for free](https://console.cloud.google.com/freetrial?redirectPath=/sql).

This page contains information about pricing for Cloud SQL.

Cloud SQL offers [two editions](https://cloud.google.com/sql/docs/mysql/editions-intro), Enterprise and Enterprise Plus. These editions provide different levels of availability, performance and data protection. The pricing for the vCPUs and memory for each edition varies. Cloud SQL Enterprise edition and Cloud SQL Enterprise Plus edition are supported by Cloud SQL for MySQL, Cloud SQL for PostgreSQL, and Cloud SQL for SQL Server.

Pricing for Cloud SQL depends on your instance type:

- [MySQL and PostgreSQL](https://cloud.google.com/sql/pricing#mysql-and-postgresql-pricing-1)
- [SQL Server](https://cloud.google.com/sql/pricing#sql-server-pricing-1)

## MySQL and PostgreSQL pricing

Cloud SQL pricing is composed of the following charges:

- [CPU and memory pricing](https://cloud.google.com/sql/pricing#cpu-and-memory-pricing-1)
- [Storage and networking pricing](https://cloud.google.com/sql/pricing#storage-and-network-pricing-1)
- [Instance pricing](https://cloud.google.com/sql/pricing#instance-pricing-1)
- [Cloud DNS pricing](https://cloud.google.com/sql/pricing#cloud-dns-pricing-1)
- [Extended support pricing](https://cloud.google.com/sql/pricing#extended-support-pricing-1)

### CPU and memory pricing

For dedicated-core instances, you choose the number of CPUs and the amount of memory you want, up to 96 CPUs and 624 GiB of memory for Enterprise edition and up to 128 CPUs and 864 GiB of memory for Enterprise Plus edition. For Cloud SQL Enterprise Plus edition for SQL Server instances, you can also choose from performance-optimized machines (up to 128 CPUs and 864 GiB of memory) and memory-optimized machines (up to 16 CPUs and 512 GiB of memory). Pricing for CPUs and memory depends on the region where your instance is located. Select your region in the dropdown on the pricing table.

Read replicas and failover replicas are charged at the same rate as stand-alone instances.

_HA_ prices are applied for instances configured for high availability, also called regional instances. [Learn more about high availability](https://cloud.google.com/sql/docs/mysql/high-availability).

Cloud SQL also offers committed use discounts (CUDs) that provide deeply discounted prices in exchange for your commitment to continuously use database instances in a particular region for a one- or three-year term. In the pricing tables on this page, the prices for CUDs are listed as commitments. For more information about these commitments, see [Committed use discounts](https://docs.cloud.google.com/sql/cud).

In the following tables:

- Select your region from the dropdown menu to see the price for that region
- Use the slider to choose **Monthly** or **Hourly** pricing
- Compare pricing between per use, 1-year, and 3-year commitments

### Enterprise edition - General Purpose machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0413 / 1 hour | $0.030975 / 1 hour | $0.019824 / 1 hour |
| Memory | $0.007 / 1 gibibyte hour | $0.00525 / 1 gibibyte hour | $0.00336 / 1 gibibyte hour |
| HA vCPUs | $0.0826 / 1 hour | $0.06195 / 1 hour | $0.039648 / 1 hour |
| HA Memory | $0.014 / 1 gibibyte hour | $0.0105 / 1 gibibyte hour | $0.00672 / 1 gibibyte hour |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Edition - N4 machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0413 / 1 hour | $0.030975 / 1 hour | $0.019824 / 1 hour |
| Memory | $0.007 / 1 gibibyte hour | $0.00525 / 1 gibibyte hour | $0.00336 / 1 gibibyte hour |
| HA vCPUs | $0.0826 / 1 hour | $0.06195 / 1 hour | $0.039648 / 1 hour |
| HA Memory | $0.014 / 1 gibibyte hour | $0.0105 / 1 gibibyte hour | $0.00672 / 1 gibibyte hour |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - C4 machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.054 / 1 hour | $0.0405 / 1 hour | $0.02592 / 1 hour |
| Memory | $0.009 / 1 gibibyte hour | $0.00675 / 1 gibibyte hour | $0.00432 / 1 gibibyte hour |
| HA vCPUs | $0.108 / 1 hour | $0.081 / 1 hour | $0.05184 / 1 hour |
| HA Memory | $0.018 / 1 gibibyte hour | $0.0135 / 1 gibibyte hour | $0.00864 / 1 gibibyte hour |
| Data Cache Storage | $0.000287671 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000575342 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - C4D machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0609 / 1 hour | $0.045675 / 1 hour | $0.029232 / 1 hour |
| Memory | $0.0102 / 1 gibibyte hour | $0.00765 / 1 gibibyte hour | $0.004896 / 1 gibibyte hour |
| HA vCPUs | $0.122 / 1 hour | $0.0915 / 1 hour | $0.05856 / 1 hour |
| HA Memory | $0.0204 / 1 gibibyte hour | $0.0153 / 1 gibibyte hour | $0.009792 / 1 gibibyte hour |
| Data Cache Storage | $0.000324 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000648 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - C4A machine series

Iowa (us-central1)

- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0537 / 1 hour | $0.040275 / 1 hour | $0.025776 / 1 hour |
| Memory | $0.0091 / 1 gibibyte hour | $0.006825 / 1 gibibyte hour | $0.004368 / 1 gibibyte hour |
| HA vCPUs | $0.1074 / 1 hour | $0.08055 / 1 hour | $0.051552 / 1 hour |
| HA Memory | $0.0182 / 1 gibibyte hour | $0.01365 / 1 gibibyte hour | $0.008736 / 1 gibibyte hour |
| Data Cache Storage | $0.000219178 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000438356 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - N2 machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0537 / 1 hour | $0.040275 / 1 hour | $0.025776 / 1 hour |
| Memory | $0.0091 / 1 gibibyte hour | $0.006825 / 1 gibibyte hour | $0.004368 / 1 gibibyte hour |
| HA vCPUs | $0.1074 / 1 hour | $0.08055 / 1 hour | $0.051552 / 1 hour |
| HA Memory | $0.0182 / 1 gibibyte hour | $0.01365 / 1 gibibyte hour | $0.008736 / 1 gibibyte hour |
| Data Cache Storage | $0.000219178 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000438356 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Storage and networking pricing

Storage and networking prices depend on the region where the instance is located. Select your region in the dropdown on the pricing table.

_HA_ prices are applied for instances configured for high availability, also called regional instances. [Learn more about high availability](https://cloud.google.com/sql/docs/mysql/high-availability).

With Hyperdisk Balanced you are billed for provisioned capacity, IOPS and throughput independently. You are billed for the total provisioned capacity of your Hyperdisk Balanced volumes until you delete them. You are charged per GiB per month. Hyperdisk Balanced charges a monthly rate for the provisioned IOPS and provisioned throughput (in MBps) in excess of the baseline values of 3,000 IOPS and 140 MBps throughput.

**Note:** Committed use discounts do not apply to storage or network prices.

In the following tables, Select your region from the dropdown menu to see the price for that region.

### Storage

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Item | Price (USD) |
| --- | --- |
| SSD storage capacity | $0.000232877 / 1 gibibyte hour |
| HDD storage capacity | $0.000123288 / 1 gibibyte hour |
| Backups (used) | $0.000109589 / 1 gibibyte hour |
| Hyperdisk Balanced Capacity | $0.000157534 / 1 gibibyte hour |
| Hyperdisk Balanced IOPS | $0.000027397 / 1 hour |
| Hyperdisk Balanced Throughput | $0.000109589 / 1 hour |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### HA Storage

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Item | Price (USD) |
| --- | --- |
| SSD storage capacity | $0.000465753 / 1 gibibyte hour |
| HDD storage capacity | $0.000246575 / 1 gibibyte hour |
| Backups (used) | $0.000109589 / 1 gibibyte hour |
| Hyperdisk Balanced HA Capacity | $0.000315068 / 1 gibibyte hour |
| Hyperdisk Balanced HA IOPS | $0.000054795 / 1 hour |
| Hyperdisk Balanced HA Throughput | $0.000219178 / 1 hour |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Network

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Item | Price (USD) |
| --- | --- |
| Ingress to Cloud SQL | Free<br>**Note**: Egress charges may apply on the source. For example, egress from Compute Engine is charged at the [external IP addresses](https://cloud.google.com/compute/all-pricing) rate. |
| Egress from Cloud SQL | Egress from Cloud SQL: See [Network Egress Pricing.](https://cloud.google.com/sql/pricing#network-egress-pricing-1) |
| IPv4 addresses while idle | $0.01 / 1 hour |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Network Egress Pricing

When network traffic leaves a Cloud SQL instance, the charge applied depends on the destination of the traffic, and in some cases, whether a partner is involved.

Internet egress is network traffic leaving a Cloud SQL instance to a client that is not a Google product, such as using a local server to read data from Cloud SQL.

| Destination | Price (USD) |
| --- | --- |
| Compute Engine instances and Cloud SQL cross-region replicas | Within the same region: free<br>Between regions within North America: $0.12/GiB<br>Between regions outside of North America: $0.12/GiB |
| Google Products (except Compute Engine and traffic to Cloud SQL cross-region replicas) | Intra-continental: free<br>Inter-continental: $0.12/GiB |
| Internet egress using [Cloud Interconnect](https://cloud.google.com/network-connectivity/docs/interconnect) | $0.05/GiB |
| Internet egress (not using Cloud Interconnect) | $0.19/GiB |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Instance pricing

Instance pricing applies only to shared-core instances. Dedicated-core instances, which can have up to 96 vCPUs and 624 GiB of memory, are charged by the number of cores and amount of memory they have.

Instance pricing is charged for every second that the instance is running (the activation policy is set to **ALWAYS**). Cloud SQL uses seconds as the time unit multiplier for usage. This means that each second of usage counts toward a full billable minute. For more details, see Billing on partial seconds.

_HA_ prices are applied for instances configured for high availability, also called regional instances. [Learn more about high availability](https://cloud.google.com/sql/docs/mysql/high-availability).

**Note:** Committed use discounts do not apply to instance prices.

In the following table:

- Select your region from the dropdown menu to see the price for that region
- Use the slider to choose **Monthly** or **Hourly** pricing
- Find the machine type you want to use to view pricing details

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Shared-Core Machine Type | Virtual CPUs | RAM (GiB) | Maximum Storage Capacity | Price (USD) |
| --- | --- | --- | --- | --- |
| db-f1-micro\* | Shared | 0.6 | 3,062 GiB | $0.0105 / 1 hour |
| db-g1-small\* | Shared | 1.7 | 3,062 GiB | $0.035 / 1 hour |
| HA db-f1-micro\* | Shared | 0.6 | 3,062 GiB | $0.021 / 1 hour |
| HA db-g1-small\* | Shared | 1.7 | 3,062 GiB | $0.07 / 1 hour |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

\*Shared CPU machine types (db-f1-micro and db-g1-small) are not covered by the [Cloud SQL SLA](https://cloud.google.com/sql/sla).

### Billing on partial seconds

Milliseconds of usage are rounded to the nearest second. If usage is under half a second, (499ms or less), it rounds down to zero and does not count toward billable usage.

For example:

- If you use an instance for 499ms, you are not billed for that second.
- If you use an instance for 500ms or 1.49 seconds, in both cases, you are billed for 1 second.
- If you use an instance for 1.5 seconds or 2.49 seconds, in both cases you are billed for 2 seconds.

### Serverless export pricing

Serverless export prices depend on the region where the instance is located. Select your region using the dropdown on the pricing table.

**Note:** Committed use discounts don't apply to serverless export prices. If you perform frequent exports of a subset of your Cloud SQL instance (for example, by using the database, table, or query parameter), then it's more cost effective for you to create a read replica for your primary instance and perform your exports from that instance. You avoid impacting your database with your exports, and lower your costs because you're paying for the read replica only, and not for each export.

In the following table, select your region from the dropdown menu to see the price for that region

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Item | Price (USD) |
| --- | --- |
| Serverless export pricing | $0.01 / 1 gibibyte |

**Note:** The price per GiB is calculated based on the disk size of the offload instance, which is the same as the disk size of the primary instance. This price isn't based on the amount of data exported.

### Cloud DNS pricing

With Cloud DNS pricing, the charge is per zone per month (regardless of whether you use your zone), and you also pay for queries against your zones. For more information, see [Cloud DNS pricing](https://cloud.google.com/dns/pricing).

### Extended support pricing

**Note:** From February 1, 2025 through April 30, 2025, Google has waived charges for extended support. Starting on May 1, 2025, all instances running on major versions that have reached end of life (EOL) will be charged for extended support.

Extended support pricing applies to Cloud SQL instances that are running major versions in extended support. Refer to the [Database version policies documentation](https://cloud.google.com/sql/docs/db-versions) for the extended support timelines of Cloud SQL major versions.

For dedicated-core instances, extended support is priced per vCPU per hour and charged for every second that the instance is running. For shared-core instances, extended support is priced per instance per hour and charged for every second that the instance is running. Extended support is charged in addition to regular instance pricing. For more details, see [Billing on partial seconds](https://cloud.google.com/sql/pricing#billing-on-partial-seconds). Pricing depends on the region where your instance is located. Select your region in the dropdown on the pricing table.

Read replicas are charged at the same rate as stand-alone instances.

HA prices are applied for instances configured for high availability, also called regional instances. [Learn more about high availability](https://cloud.google.com/sql/docs/mysql/high-availability).

**Note:** Committed use discounts don't apply to extended support prices.

In the following table, select your region from the dropdown menu to see the price for that region.

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Extended support price | Year 1 & Year 2 Price (USD) | Year 3 Price (USD) |
| --- | --- | --- |
| vCPUs | $0.07 / 1 hour | $0.14 / 1 hour |
| HA vCPUs | $0.14 / 1 hour | $0.28 / 1 hour |
| db-f1-micro | $0.018 / 1 hour | $0.035 / 1 hour |
| HA db-f1-micro | $0.035 / 1 hour | $0.07 / 1 hour |
| db-g1-small | $0.035 / 1 hour | $0.07 / 1 hour |
| HA db-g1-small | $0.07 / 1 hour | $0.14 / 1 hour |

Extended support pricing

### Cloud SQL free trial

Cloud SQL free trial let you evaluate how Cloud SQL performs in real-world scenarios and try Cloud SQL features and capabilities at no cost for a trial period. For more details, see [Cloud SQL free trial documentation page](https://cloud.google.com/sql/docs/mysql/free-trial-instance). You can upgrade from a free trial instance to a paid instance to continue using your resources beyond the free trial period and remove any free trial restrictions. If you choose to upgrade your free trial to a paid instance, you will be charged according to the pricing on this page.

## SQL Server pricing

Cloud SQL for SQL Server is composed of the following charges:

- [CPU and memory pricing](https://cloud.google.com/sql/pricing#cpu-and-memory-pricing)
- [Storage and networking pricing](https://cloud.google.com/sql/pricing#storage-and-networking-2)
- [Licensing](https://cloud.google.com/sql/pricing#licensing-2)
- [Cloud DNS pricing](https://cloud.google.com/sql/pricing#cloud-dns-pricing-2)

### CPU and memory pricing

For dedicated-core instances, you choose the number of CPUs and the amount of memory you want, up to 96 CPUs and 624 GiB of memory. For Cloud SQL Enterprise Plus edition instances, you can choose from Performance-optimized machines (up to 128 CPUs and 864 GiB of memory) and Memory-optimized machines (up to 16 CPUs and 512 GiB of memory). Pricing for CPUs and memory depends on the region where your instance is located. Select your region in the dropdown on the pricing table.

Read replicas and failover replicas are charged at the same rate as stand-alone instances.

_HA_ prices are applied for instances configured for high availability, also called regional instances. [Learn more about high availability](https://cloud.google.com/sql/docs/mysql/high-availability).

Cloud SQL also offers committed use discounts (CUDs) that provide deeply discounted prices in exchange for your commitment to continuously use database instances in a particular region for a one- or three-year term. In the pricing tables on this page, the prices for CUDs are listed as commitments. For more information about these commitments, see [Committed use discounts](https://docs.cloud.google.com/sql/cud).

In the following tables:

- Select your region from the dropdown menu to see the price for that region
- Use the slider to choose **Monthly** or **Hourly** pricing
- Compare pricing between per use, 1-year, and 3-year commitments

### Enterprise edition General Purpose machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0413 / 1 hour | $0.030975 / 1 hour | $0.019824 / 1 hour |
| Memory | $0.007 / 1 gibibyte hour | $0.00525 / 1 gibibyte hour | $0.00336 / 1 gibibyte hour |
| HA vCPUs | $0.0826 / 1 hour | $0.06195 / 1 hour | $0.039648 / 1 hour |
| HA Memory | $0.014 / 1 gibibyte hour | $0.0105 / 1 gibibyte hour | $0.00672 / 1 gibibyte hour |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Edition - N4 machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0413 / 1 hour | $0.030975 / 1 hour | $0.019824 / 1 hour |
| Memory | $0.007 / 1 gibibyte hour | $0.00525 / 1 gibibyte hour | $0.00336 / 1 gibibyte hour |
| HA vCPUs | $0.0826 / 1 hour | $0.06195 / 1 hour | $0.039648 / 1 hour |
| HA Memory | $0.014 / 1 gibibyte hour | $0.0105 / 1 gibibyte hour | $0.00672 / 1 gibibyte hour |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - C4 machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.054 / 1 hour | $0.0405 / 1 hour | $0.02592 / 1 hour |
| Memory | $0.009 / 1 gibibyte hour | $0.00675 / 1 gibibyte hour | $0.00432 / 1 gibibyte hour |
| HA vCPUs | $0.108 / 1 hour | $0.081 / 1 hour | $0.05184 / 1 hour |
| HA Memory | $0.018 / 1 gibibyte hour | $0.0135 / 1 gibibyte hour | $0.00864 / 1 gibibyte hour |
| Data Cache Storage | $0.000287671 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000575342 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - C4D machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0609 / 1 hour | $0.045675 / 1 hour | $0.029232 / 1 hour |
| Memory | $0.0102 / 1 gibibyte hour | $0.00765 / 1 gibibyte hour | $0.004896 / 1 gibibyte hour |
| HA vCPUs | $0.122 / 1 hour | $0.0915 / 1 hour | $0.05856 / 1 hour |
| HA Memory | $0.0204 / 1 gibibyte hour | $0.0153 / 1 gibibyte hour | $0.009792 / 1 gibibyte hour |
| Data Cache Storage | $0.000324 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000648 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - N2 machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0537 / 1 hour | $0.040275 / 1 hour | $0.025776 / 1 hour |
| Memory | $0.0091 / 1 gibibyte hour | $0.006825 / 1 gibibyte hour | $0.004368 / 1 gibibyte hour |
| HA vCPUs | $0.1074 / 1 hour | $0.08055 / 1 hour | $0.051552 / 1 hour |
| HA Memory | $0.0182 / 1 gibibyte hour | $0.01365 / 1 gibibyte hour | $0.008736 / 1 gibibyte hour |
| Data Cache Storage | $0.000219178 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000438356 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Enterprise Plus edition - Memory optimized N2 machine series

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- Oklahoma (us-central2)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

Show discount options

|  | Price (USD)<br>\* | Cloud SQL CUD - 1 Year\* (USD) | Cloud SQL CUD - 3 Year\* (USD) |
| --- | --- | --- | --- |
| vCPUs | $0.0537 / 1 hour | $0.040275 / 1 hour | $0.025776 / 1 hour |
| Memory | $0.0161 / 1 gibibyte hour | $0.012075 / 1 gibibyte hour | $0.007728 / 1 gibibyte hour |
| HA vCPUs | $0.1074 / 1 hour | $0.08055 / 1 hour | $0.051552 / 1 hour |
| HA Memory | $0.0322 / 1 gibibyte hour | $0.02415 / 1 gibibyte hour | $0.015456 / 1 gibibyte hour |
| Data Cache Storage | $0.000219178 / 1 gibibyte hour | - | - |
| HA Data Cache Storage | $0.000438356 / 1 gibibyte hour | - | - |

\* Each consumption model has a unique ID. You may need to opt-in to be eligible for consumption model discounts. Click [here](https://cloud.google.com/docs/cuds-multiprice#how-to-opt-in) to learn more.

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Storage and networking pricing

Storage and networking prices depend on the region where the instance is located. Select your region in the dropdown on the pricing table.

_HA_ prices are applied for instances configured for high availability, also called regional instances. [Learn more about high availability](https://cloud.google.com/sql/docs/mysql/high-availability).

With Hyperdisk Balanced you are billed for provisioned capacity, IOPS and throughput independently. You are billed for the total provisioned capacity of your Hyperdisk Balanced volumes until you delete them. You are charged per GiB per month. Hyperdisk Balanced charges a monthly rate for the provisioned IOPS and provisioned throughput (in MBps) in excess of the baseline values of 3,000 IOPS and 140 MBps throughput.

**Note:** Committed use discounts do not apply to storage or network prices.

In the following tables, Select your region from the dropdown menu to see the price for that region.

### Storage

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Item | Price (USD) |
| --- | --- |
| SSD storage capacity | $0.000465753 / 1 gibibyte hour |
| Backups (used) | $0.000109589 / 1 gibibyte hour |
| Hyperdisk Balanced Capacity | $0.000157534 / 1 gibibyte hour |
| Hyperdisk Balanced IOPS | $0.000027397 / 1 hour |
| Hyperdisk Balanced Throughput | $0.000109589 / 1 hour |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### HA Storage

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Item | Price (USD) |
| --- | --- |
| SSD storage capacity | $0.000465753 / 1 gibibyte hour |
| Backups (used) | $0.000109589 / 1 gibibyte hour |
| Hyperdisk Balanced HA Capacity | $0.000315068 / 1 gibibyte hour |
| Hyperdisk Balanced HA IOPS | $0.000054795 / 1 hour |
| Hyperdisk Balanced HA Throughput | $0.000219178 / 1 hour |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Network

Iowa (us-central1)

- Johannesburg (africa-south1)
- Taiwan (asia-east1)
- Hong Kong (asia-east2)
- Tokyo (asia-northeast1)
- Osaka (asia-northeast2)
- Seoul (asia-northeast3)
- Mumbai (asia-south1)
- Delhi (asia-south2)
- Singapore (asia-southeast1)
- Jakarta (asia-southeast2)
- Bangkok (asia-southeast3)
- Kuala Lumpur (asia-southeast4)
- Sydney (australia-southeast1)
- Melbourne (australia-southeast2)
- Warsaw (europe-central2)
- Finland (europe-north1)
- Stockholm (europe-north2)
- Madrid (europe-southwest1)
- Belgium (europe-west1)
- Berlin (europe-west10)
- Turin (europe-west12)
- London (europe-west2)
- Frankfurt (europe-west3)
- Netherlands (europe-west4)
- Zurich (europe-west6)
- Milan (europe-west8)
- Paris (europe-west9)
- Doha (me-central1)
- Dammam (me-central2)
- Tel Aviv (me-west1)
- Montreal (northamerica-northeast1)
- Toronto (northamerica-northeast2)
- Mexico (northamerica-south1)
- Sao Paulo (southamerica-east1)
- Santiago (southamerica-west1)
- Iowa (us-central1)
- South Carolina (us-east1)
- Northern Virginia (us-east4)
- Columbus (us-east5)
- Alabama (us-east7)
- Dallas (us-south1)
- Oregon (us-west1)
- Los Angeles (us-west2)
- Salt Lake City (us-west3)
- Las Vegas (us-west4)
- Phoenix (us-west8)

| Item | Price (USD) |
| --- | --- |
| Ingress to Cloud SQL | Free<br>**Note**: Egress charges may apply on the source. For example, egress from Compute Engine is charged at the [external IP addresses](https://cloud.google.com/compute/all-pricing) rate. |
| Egress from Cloud SQL | Egress from Cloud SQL: See [Network Egress Pricing.](https://cloud.google.com/sql/pricing#network-egress-pricing-2) |
| IPv4 addresses while idle | $0.01 / 1 hour |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Network Egress Pricing

When network traffic leaves a Cloud SQL instance, the charge applied depends on the destination of the traffic, and in some cases, whether a partner is involved.

Internet egress is network traffic leaving a Cloud SQL instance to a client that is not a Google product, such as using a local server to read data from Cloud SQL.

| Destination | Price (USD) |
| --- | --- |
| Compute Engine instances | Within the same region: free<br>Between regions within North America: $0.12/GiB<br>Between regions outside of North America: $0.12/GiB |
| Google Products (except Compute Engine) | Intra-continental: free<br>Inter-continental: $0.12/GiB |
| Internet egress using [Cloud Interconnect](https://cloud.google.com/network-connectivity/docs/interconnect) | $0.05/GiB |
| Internet egress (not using Cloud Interconnect) | $0.19/GiB |

If you pay in a currency other than USD, the prices listed in your currency on [Cloud Platform SKUs](https://cloud.google.com/skus/) apply.

### Licensing

In addition to instance and resource pricing, SQL Server also has a licensing component. High availability, or regional instances, will only incur the cost for a single license for the active resource.

**Note:** As a managed service, Cloud SQL does not support BYOL (Bring your own license).

You can learn more about instance creation [here](https://cloud.google.com/sql/docs/mysql/instance-settings).

**Note:** Committed Use Discounts do not apply to licenses.

| License | Price per Core Hour (USD) |
| --- | --- |
| **Enterprise** | $0.47 |
| **Standard** | $0.13 |
| **Web** | $0.01134 |
| **Express** | $0 |

Microsoft SQL Server licensing requires a core license to be assigned to each virtual CPU on your instance, with a four core minimum for each instance. Instances with fewer than 4 vCPUs will be charged for SQL Server at 4 times the license rate to comply with these requirements. For instances with 4 or more vCPUs, you will be charged for the number of SQL Server licenses that is equal to the number of vCPUs.

Disabling [simultaneous multithreading (SMT)](https://cloud.google.com/sql/docs/sqlserver/create-instance#smt-create-instance) reduces the number of virtual CPUs (vCPUs) per core from 2 to 1, which in turn might reduce your SQL Server licensing costs. Disabling SMT doesn't change the compute engine price for SQL Server. You are billed for the number of vCPUs defined in the SQL Server CPU configuration. The following examples show how disabling SMT affects your billing:

| User | SMT: enabled or disabled | Number of vCPUs on the instance | Number of vCPUs the SQL Server licensing fees are calculated for | Number of vCPUs the compute charges are calculated for |
| --- | --- | --- | --- | --- |
| User1 | Enabled | 8 | 8 | 8 |
| User2 | Disabled | 8 | 4 | 8 |
| User3 | Disabled | 6 | 4 | 6 |

Note that despite disabling SMT, User3's SQL Server license fees are calculated for 4 vCPUs because SQL Server licensing requires a core license to be assigned to each virtual CPU on your instance, with a minimum of four cores for each instance.

SQL Server instance licenses are charged a **1 minute minimum.** After 1 minute, SQL Server instance licenses are charged in **1 second increments**.

### Cloud DNS pricing

With Cloud DNS pricing, the charge is per zone per month (regardless of whether you use your zone), and you also pay for queries against your zones. For more information, see [Cloud DNS pricing](https://cloud.google.com/dns/pricing).

## What's next

- Refer to the [Pricing Overview documentation](https://cloud.google.com/pricing).
- Try the [Pricing Calculator](https://cloud.google.com/products/calculator).
- Learn more about [instance settings](https://cloud.google.com/sql/docs/mysql/instance-settings).
- Learn more about the [high availability configuration](https://cloud.google.com/sql/docs/mysql/high-availability).

## Request a custom quote

With Google Cloud's pay-as-you-go pricing, you only pay for the services you use. Connect with our sales team to get a custom quote for your organization.

[Contact sales](https://cloud.google.com/contact?direct=true)