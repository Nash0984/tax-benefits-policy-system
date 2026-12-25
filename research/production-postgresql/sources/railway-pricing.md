Source: https://railway.com/pricing.md
Title: 
Fetched: 2026-12-25T00:23:04.383Z

---
title: Railway Pricing
description: Pay only for what your app uses, by the second. No overprovisioning, no idle markup.
url: https://railway.com/pricing
---

# Pricing

Railway charges per-second for the CPU, memory, and disk your services actually use. No overprovisioning, no idle markup, no surprises. Outgoing bandwidth and object storage are billed per GB.

## Plans

The plan fee covers included usage and platform limits. Resource usage beyond the included credits is billed at the rates below.

| Plan | Monthly fee | Included usage | Max per service | Replicas | Log history |
| --- | --- | --- | --- | --- | --- |
| Free Trial | $0 | $5 one-time credit (30 days) | 2 vCPU / 1 GB | 2 | 7 days |
| Free | $0 | $5/month | 1 vCPU / 0.5 GB | 1 | 3 days |
| Hobby | $5 | $5/month | 48 vCPU / 48 GB | 6 | 7 days |
| Pro | $20 | $20/month | 1,000 vCPU / 1 TB | 42 | 30 days |
| Enterprise | Custom | Custom | Custom | Custom | Custom |

- Free Trial — $5 in credits for 30 days to try Railway. No credit card required. Up to 2 vCPU / 1 GB per service, 2 replicas, and 7-day log history.
- Free — $0/month with $5 of monthly usage credits. No credit card required. Services are serverless: they sleep after 5 to 10 minutes without outbound traffic and wake on the next request; Hobby and above run always-on. One-click Postgres, Redis, MySQL and MongoDB; managed databases start on Hobby. Up to 1 vCPU / 0.5 GB per service, 1 replica, and 3-day log history.
- Hobby — $5/month, including $5 of monthly usage credits. For solo developers and side projects. Up to 48 vCPU / 48 GB per service, 6 replicas, and 7-day log history.
- Pro — $20/month per workspace, including $20 of monthly usage credits. Seats are unlimited and included — the fee is per workspace, not per seat. For teams shipping to production. Up to 1,000 vCPU / 1 TB per service, 42 replicas, and 30-day log history.
- Enterprise — custom pricing with contractual SLAs, SSO, SCIM directory provisioning, dedicated support, and procurement options. See https://railway.com/enterprise.

## Usage-based prices

Resource consumption is billed in addition to the plan fee, per second. The per-month column is the same rate over the billing month (the canonical monthly constants the per-second rates derive from), for comparison only — billing is always per-second, so stopped services cost nothing.

| Resource | Rate | ≈ Per month |
| --- | --- | --- |
| Memory | $0.00000386 per GB/s | $10 per GB |
| CPU | $0.00000772 per vCPU/s | $20 per vCPU |
| Volumes | $0.00000006 per GB/s | $0.15 per GB |
| Egress | $0.05 per GB (services) | — |
| Object Storage | $0.015 per GB-month, free egress | — |

These are the same rates used in your billing. All usage is metered per second (except egress and object storage).

## What small apps cost

We measured four small apps on Railway in December 2026. Each service ran as one replica in US East (Virginia) for 48 hours while a load generator sent one request a second, about 2.6 million requests a month with nine reads to every write. Each total is the app's average memory, CPU and volume use at the rates above over a 30-day month, plus the bytes it sent to the internet.

| App | Services | Memory | CPU | Resources a month | Hobby bill |
| --- | --- | --- | --- | --- | --- |
| Express API | API, Postgres | 0.17 GB | 0.004 vCPU | $2.12 | $5 |
| Rails API with Sidekiq | Puma, Sidekiq, Postgres, Redis | 0.32 GB | 0.015 vCPU | $4.08 | $5 |
| Next.js, server-rendered | Next.js, Postgres | 0.25 GB | 0.013 vCPU | $3.13 | $5 |
| Strapi (template) | Strapi, Postgres | 0.26 GB | 0.006 vCPU | $2.90 | $5 |

Each app fits in the $5 of usage the Hobby plan includes, so the bill was the $5 plan fee. Memory was most of every total, so these apps cost nearly as much idle as at one request a second. Line-by-line breakdowns:

- Express API: https://railway.com/guides/express#what-does-an-express-api-with-postgres-cost-to-run-on-railway
- Rails API with Sidekiq: https://railway.com/guides/rails#what-does-a-rails-app-with-sidekiq-cost-to-run-on-railway
- Next.js, server-rendered: https://railway.com/guides/nextjs#what-does-a-next.js-app-cost-to-run-on-railway
- Strapi (template): https://railway.com/guides/strapi#what-does-strapi-cost-to-run-on-railway

## Capping what you spend

Every plan can set usage limits, on the workspace usage page (https://railway.com/workspace/usage) or with `railway usage limit set`. A custom email alert emails you when compute usage for the billing cycle reaches the amount you choose, and leaves your services running. A hard limit is the most you'll pay for compute in a billing cycle: Railway emails you at 75% and 90% of it, and at 100% takes the workspace's workloads offline so usage stops. Raising or removing the limit redeploys the stopped services. Set the alert below the hard limit so you hear about growth before anything stops. Railway Agent usage has its own limit, separate from compute. Details: https://docs.railway.com/pricing/cost-control

## Websites and CDN

Static Websites serve pre-compressed files directly from Railway CDN across 28 global locations with zero running containers, free edge bandwidth, and no sleeping on Free. Dynamic Websites (SSR apps like Next.js, Astro, SvelteKit, and TanStack Start) run behind Railway CDN with automatic deploy cache purging and bill at standard per-second container rates. Static releases support up to 25 MiB per file, 1 GiB uncompressed per release, and up to 2,048 routing rules (`vercel.json`, `_redirects`, and `_headers`).

| Plan | Static Websites | Global edge bandwidth | Dynamic Websites (SSR) | Custom domains | Edge rules |
| --- | --- | --- | --- | --- | --- |
| Free Trial | Free | Free | Usage-based | 1 | None |
| Free | Free | Free | Usage-based | 0 | None |
| Hobby | Free | Free | Usage-based | 2 | 3 |
| Pro | Free | Free | Usage-based | 20 | 5 |
| Enterprise | Free | Free | Usage-based | Unlimited | Custom |

Details: https://railway.com/websites

## VMs (sandboxes, cloud agents, Express)

Sandboxes, cloud agents and Express runs are isolated Linux VMs. Sandboxes are created from the CLI, the TypeScript SDK, or the dashboard. VMs bill on VM rates instead of the container rates above. You pay for the CPU a VM uses and the memory it holds while it's awake, even when it's idle. Sleeping or destroyed VMs cost nothing. Deployed services bill at the service rates above, whatever they run on.

| Resource | Per month | Per minute |
| --- | --- | --- |
| Memory | $20 per GB, while awake | $0.000463 per GB |
| CPU | $40 per vCPU, active use only | $0.000926 per vCPU |
| Egress | $0.05 per GB | — |

VM usage draws from the same included credit as the rest of your plan.

Sandbox limits by plan:

| Plan | Running sandboxes per environment | Default size | Maximum size | Default idle timeout | Idle timeout range |
| --- | --- | --- | --- | --- | --- |
| Free Trial | 10 | 2 vCPU / 2 GB | 2 vCPU / 2 GB | 5 min | Up to 30 days |
| Free | 10 | 2 vCPU / 2 GB | 2 vCPU / 2 GB | 5 min | Up to 30 days |
| Hobby | 50 | 4 vCPU / 4 GB | 8 vCPU / 8 GB | 30 min | Up to 30 days, or never |
| Pro | 100 | 8 vCPU / 8 GB | 24 vCPU / 24 GB | 30 min | Up to 30 days, or never |
| Enterprise | Custom | 8 vCPU / 8 GB | Custom | 30 min | Up to 120 min, or never |

Size is the VM ceiling a sandbox can use; billing follows actual use. Request a size up to the maximum with the `resources` field on the `sandboxCreate` API mutation. Checkpoints, forks, templates, private networking, and public domains are available on every plan. Details: https://railway.com/sandboxes and https://docs.railway.com/sandboxes

## Platform limits by plan

| Plan | Projects | Services | Members per project | Max volume size | Custom domains | Concurrent builds |
| --- | --- | --- | --- | --- | --- | --- |
| Free Trial | 2 | 5 | 3 | 500 MB | 1 | 3 |
| Free | 1 | 3 | 1 | 500 MB | 0 | 1 |
| Hobby | 50 | 50 | 3 | 5 GB | 2 | 3 |
| Pro | 100 | 100 | Unlimited | 1000 GB | 20 | 10 |

Enterprise limits are set per agreement.

## Committed spend

Annual committed spend unlocks longer log retention, SSO, SCIM directory provisioning, RBAC, and extended audit logs. Enterprise agreements add HIPAA BAAs, dedicated VMs, and support SLOs. Pricing is tailored to your workload — reach out to sales at https://railway.com/enterprise to talk through options.

## Common questions

- **Which plan is right for me?** Free is for trying Railway and running a small app at no cost. Hobby is for indie hackers and developers to build and deploy personal projects. Pro is for professional developers and their teams shipping to production. Enterprise is for dev teams building and deploying production applications with large replica size, SLA, and/or compliance needs.
- **What does the Free plan include?** The Free plan costs $0 per month and includes $5 of usage credits every month, with no credit card required. Services sleep after a few minutes without outbound traffic and wake on the next request. You get 1 project with up to 3 services, up to 1 vCPU and 0.5 GB of RAM per service, 0.5 GB of volume storage, and one-click Postgres, Redis, MySQL and MongoDB. The Free plan does not expire.
- **Do services on the Free plan sleep or spin down?** Container services on the Free plan are serverless: after 5 to 10 minutes without outbound traffic they sleep, and the next request wakes them. Sleep is based on outbound traffic, so a bot holding a WebSocket or a worker polling a queue keeps itself awake. Static Websites run zero containers and never sleep. Hobby and above run always-on.
- **How does the trial work?** Every new account starts with a 30-day trial that includes a one-time grant of $5 in credits, with no credit card required. The credits apply to any usage on the platform. When the trial ends or the credits run out, running deployments are stopped. You can then downgrade to the Free plan from the Plans page and redeploy within its limits, or upgrade to Hobby or Pro. If you upgrade while you still have trial credits, the remaining balance carries over to your new plan.
- **How does the Hobby plan included usage work?** Your Hobby plan subscription includes $5 of usage per month. If your total usage at the end of your billing period is $5 or less, you will not be charged extra for usage. If your total usage exceeds $5 in any given billing period, you will be charged total usage.
- **Does included usage on Hobby accumulate?** Included usage is reset at the end of every billing cycle and does not accumulate over time.
- **How are Railway Websites billed?** Static Websites and global edge bandwidth across 28 Railway CDN locations are free on every plan, with zero running containers and no sleeping on Free. Dynamic Websites (SSR apps like Next.js, Astro, SvelteKit, or TanStack Start) run behind Railway CDN and bill at standard per-second container rates for CPU, RAM, and origin egress, drawing from the same included plan credits.
- **How are sandboxes and agents billed?** Sandboxes, cloud agents and Express runs are VMs and bill at VM rates: $20 per GB of memory per month and $40 per vCPU per month, priced per minute, plus $0.05 per GB of egress. You pay for the CPU a VM uses and the memory it holds while it's awake. A VM waiting on a model or a user uses little CPU, but the memory it holds still bills until the sandbox is destroyed or the agent sleeps: 0.4 GB held for a month is about $8. Sleeping or destroyed VMs cost nothing, and an idle timeout destroys forgotten sandboxes automatically. VM usage draws from the same included credit as the rest of your plan.
- **How can I get a receipt?** When you make a payment, you will receive an email with your invoice and receipt attached. You can also find your billing history in Account > Billing.
- **How to add company details on my invoice?** Head to Account > Billing and click 'Manage Subscription'. From there, you can update your billing information, including billing address and Tax ID.
- **What payment methods are accepted?** Railway accepts credit cards for plan subscriptions and usage. We support invoice payments for customers on the Enterprise plan.
- **Can I try Railway without a credit card?** Yes. Neither the trial nor the Free plan requires a credit card. You only need to add a card to upgrade to Hobby or Pro.
- **Can I upgrade or downgrade at any time?** You can upgrade at any time. You get access to the new plan's features and resource limits as soon as the upgrade completes. A downgrade from Pro to Hobby takes effect immediately. Railway prorates the subscription fees for the rest of the cycle.
- **What happens when I cancel my subscription?** When you cancel your subscription, if you're on Hobby or Pro, your plan will remain active through the end of your current billing period, and any usage will be charged at the end of the period. If you are on the Hobby plan and using prepaid credits as your payment method, your subscription will be canceled immediately and any credit balance you may have will be forfeited.

More detail: https://docs.railway.com/reference/pricing/plans

## Related

- Websites: https://railway.com/websites
- Features: https://railway.com/features
- Sandboxes: https://railway.com/sandboxes
- Enterprise: https://railway.com/enterprise
- Customers: https://railway.com/customers
- Docs: https://docs.railway.com
- Home: https://railway.com

## Open this page

<https://railway.com/pricing> — [Open in browser](https://railway.com/pricing)
