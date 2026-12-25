Source: https://docs.railway.com/pricing/plans
Title: Pricing Plans | Railway Docs
Fetched: 2026-12-25T00:22:55.636Z

# Pricing Plans

Railway plans and pricing are designed to give you maximum resources while only charging you for your usage. We charge a base subscription price, which goes towards your resources and usage.

## [Plans](https://docs.railway.com/pricing/plans\#plans)

Railway offers four plans in addition to a [Trial](https://docs.railway.com/pricing/free-plan#trial):

|  |  |
| --- | --- |
| **Free** | For small apps that can sleep when idle, with $5 of free usage per month and no credit card. See [Free plan](https://docs.railway.com/pricing/free-plan) |
| **Hobby** | For indie hackers and developers to build and deploy personal projects |
| **Pro** | For professional developers and their teams shipping to production |
| **Enterprise** | For teams building and deploying production applications with the need for enterprise features related to compliance, SLAs, and account management |

### [Subscription pricing](https://docs.railway.com/pricing/plans\#subscription-pricing)

Each Railway account needs an active subscription. The base subscription fee allows you to use the Railway platform and features included in the tier of your subscription. The subscription fee goes towards your usage-costs on the platform.

| Plan | Price |
| --- | --- |
| **Free** | $0 / month |
| **Hobby** | $5 / month |
| **Pro** | $20 / month |
| **Enterprise** | Custom |

Read more about Railway's plans at [railway.com/pricing](https://railway.com/pricing).

Curious about potential savings? [Upload your current invoice](https://railway.com/pricing#pricing-invoice) and see how much you can save by running your workloads on Railway.

### [Default plan resources](https://docs.railway.com/pricing/plans\#default-plan-resources)

Depending on the plan you are on, you are allowed to use up these resources per service.

| Plan | **Replicas** | **RAM** | **CPU** | **Ephemeral Storage** | **Volume Storage** | **Image Size** |
| --- | --- | --- | --- | --- | --- | --- |
| **Free** | **1** | **0.5 GB** | **1 vCPU** | **1 GB** | **0.5 GB** | **4 GB** |
| **Trial** | **2** | **1 GB** | **2 vCPU** | **1 GB** | **0.5 GB** | **4 GB** |
| **Hobby** | **6** | **48 GB** | **48 vCPU** | **100 GB** | **5 GB** | **100 GB** |
| **Pro** | **42** | **1 TB** | **1,000 vCPU** | **100 GB** | **1 TB \*** | **Unlimited** |
| **Enterprise** | **50** | **2.4 TB** | **2,400 vCPU** | **100 GB** | **5 TB \*** | **Unlimited** |

Note that these are maximum values and include replica multiplication.

\\* For Volumes, Pro users and above can self-serve to increase their volume up to 1 TB. Check out [this guide](https://docs.railway.com/volumes#live-resizing-the-volume) for information.

### [Resource usage pricing](https://docs.railway.com/pricing/plans\#resource-usage-pricing)

On top of the base subscription fee above, Railway charges for the resources that you consume.

Service builds are free. Railway does not charge for build CPU, memory, base-image downloads, image exports, or image storage. Static [Websites](https://docs.railway.com/websites) are also free on all plans with zero running containers and unmetered static bandwidth and requests, while dynamic websites are billed on container resource usage.

You are only charged for the resources you actually use, which helps prevent runaway cloud costs and provides assurances that you're always getting the best deal possible on your cloud spend.

| Resource | Resource Price |
| --- | --- |
| **RAM** | $10 / GB / month ($0.000231 / GB / minute) |
| **CPU** | $20 / vCPU / month ($0.000463 / vCPU / minute) |
| **Network Egress** | $0.05 / GB ($0.000000047683716 / KB) |
| [**Volume Storage**](https://docs.railway.com/volumes) | $0.15 / GB / month ($0.000003472222222 / GB / minute) |

To learn more about controlling your resource usage costs, read the FAQ on [How do I prevent spending more than I want to?](https://docs.railway.com/pricing/faqs#how-do-i-prevent-spending-more-than-i-want-to)

### [VM pricing](https://docs.railway.com/pricing/plans\#vm-pricing)

Workloads that run on Railway's virtual machine primitive, such as [sandboxes](https://docs.railway.com/sandboxes) and [cloud agents](https://docs.railway.com/cloud-agents), are billed at VM rates instead of the container rates above. Charges follow measured CPU use, memory in use (including the operating system and filesystem cache), and outbound traffic. Memory remains billable while a VM waits for work, along with any background CPU use or outbound traffic. Once destroyed, the VM incurs no further compute usage.

| Resource | Resource Price |
| --- | --- |
| **RAM** | $0.000463 / GB / minute ($20 / GB / month) |
| **CPU** | $0.000926 / vCPU / minute ($40 / vCPU / month) |
| **Network Egress** | $0.05 / GB |

The monthly figures are what a VM would cost if it held a full GB or kept a full vCPU busy for the entire month. VM usage is metered per minute and draws from the same [included usage](https://docs.railway.com/pricing/plans#included-usage) as the rest of your plan.

To keep sandbox costs down, destroy sandboxes when you're done or rely on the [idle timeout](https://docs.railway.com/sandboxes#idle-timeout), and prefer [checkpoints](https://docs.railway.com/sandboxes#checkpoints) over long-lived sandboxes for state you reuse.

Each environment can run a limited number of sandboxes and hold a limited number of checkpoints, counted separately: 10 sandboxes and 1,000 checkpoints on Trial and Free, 50 and 5,000 on Hobby, and 100 and 10,000 on Pro. See [Sandbox limits](https://docs.railway.com/sandboxes#limits).

## [Included usage](https://docs.railway.com/pricing/plans\#included-usage)

The Hobby plan includes $5 of resource usage per month.

If your total resource usage at the end of your billing period is $5 or less, you will not be charged for resource usage. If your total resource usage exceeds $5 in any given billing period, you will be charged the delta.

Included resource usage is reset at the end of every billing cycle and does not accumulate over time.

**Examples**:

- If your resource usage is $3, your total bill for the cycle will be $5. You are only charged the subscription fee because your resource usage is below $5 and therefore included in your subscription
- If your resource usage is $7, your total bill for the cycle will be $7 ($5 subscription fee + $2 of usage), because your resource usage exceeds the included resource usage

Similarly, the Pro plan includes $20 of resource usage per month and the same examples and billing logic apply. If your usage stays within $20, you'll only pay the subscription fee. If it exceeds $20, you'll be charged the difference on top of the subscription.

### [Additional services](https://docs.railway.com/pricing/plans\#additional-services)

Railway offers [Business Class Support](https://docs.railway.com/platform/support#business-class) as an add-on service to the Pro plan. Business Class Support is included with Enterprise. [Contact us](mailto:team@railway.com?subject=Business%20Class%20Support) to get started.

## [Image retention policy](https://docs.railway.com/pricing/plans\#image-retention-policy)

Railway retains images for a period of time after a deployment is removed. This is to allow for rollback to a previous deployment.

| Plan | **Policy** |
| --- | --- |
| **Free / Trial** | **24 hours** |
| **Hobby** | **72 hours** |
| **Pro** | **120 hours** |
| **Enterprise** | **360 hours** |

When a deployment is removed, the image will be retained for the duration of the policy.

Rolling back a removed deployment within the retention policy will restore the previous image, settings, and all variables with a new deployment; no redeployment is required.

A removed deployment that is outside of the retention policy will not have the option to rollback; instead, you will need to use the redeploy feature. This will rebuild the image from the original source code with the deployment's original variables.

## [One-time Grant of Credits on the Free Trial](https://docs.railway.com/pricing/plans\#one-time-grant-of-credits-on-the-free-trial)

Users who create a new Trial account receive a free one-time grant of $5. Railway will expend any free credit before consuming any purchased credits. Trial plan users are unable to purchase credits without upgrading to the Hobby plan.

Learn more about Railway's Free Trial [here](https://docs.railway.com/pricing/free-plan#trial).

## [Partial month charges](https://docs.railway.com/pricing/plans\#partial-month-charges)

In some cases, your billing method may be charged for the partial amount of your bill earlier in the billing cycle.
This ensures that your account remains in good standing, and helps us mitigate risk and fraud.

## [FAQs](https://docs.railway.com/pricing/plans\#faqs)

### [Which plan is right for me?](https://docs.railway.com/pricing/plans\#which-plan-is-right-for-me)

- **Free** is for small apps that can sleep when idle, with no credit card
- **Hobby** is for indie hackers and developers to build and deploy personal projects
- **Pro** is for professional developers and their teams shipping to production
- **Enterprise** is for dev teams building and deploying production applications with the need for enterprise features related to compliance, SLAs, and account management

### [Can I upgrade or downgrade at any time?](https://docs.railway.com/pricing/plans\#can-i-upgrade-or-downgrade-at-any-time)

You can upgrade at any time. You get access to the new plan's features and resource limits as soon as the upgrade completes.

A downgrade from Pro to Hobby takes effect immediately. Railway prorates the subscription fees for the rest of the cycle.

### [What is the difference between subscription and resource usage?](https://docs.railway.com/pricing/plans\#what-is-the-difference-between-subscription-and-resource-usage)

There are two main components to your bill:

| Component | Description |
| --- | --- |
| **Subscription** | Cost of the plan you're on |
| **Resource Usage** | Cost of the resources you've consumed: `[cost per unit] x [used units]` |

Subscription is a flat fee you pay monthly for the tier you're subscribed to, and Resource Usage varies according to your resource consumption for the month.

### [Can I add collaborators to my project?](https://docs.railway.com/pricing/plans\#can-i-add-collaborators-to-my-project)

Railway's Pro and Enterprise plans are designed for collaboration. These plans allow you to add members to your workspace and manage their permissions.

Read more about adding members to your Pro or Enterprise workspace [here](https://docs.railway.com/projects/workspaces#inviting-members).

### [How long does Railway keep my volume data if I am no longer on a paid plan?](https://docs.railway.com/pricing/plans\#how-long-does-railway-keep-my-volume-data-if-i-am-no-longer-on-a-paid-plan)

Railway will delete your data from the platform as per the timeline below after sufficient warning.

| Plan | Days |
| --- | --- |
| **Free or Trial plan** | 30 days after expiry |
| **Hobby plan** | 60 days after cancellation |
| **Pro plan** | 90 days after cancellation |

### [Is the hobby plan free?](https://docs.railway.com/pricing/plans\#is-the-hobby-plan-free)

No. The Hobby Plan is $5 a month, and it includes a resource usage credit of $5. Even if you do not use the $5 in usage (CPU, Memory, egress), you always pay the $5 subscription fee.

### [Can I get the hobby plan subscription fee waived?](https://docs.railway.com/pricing/plans\#can-i-get-the-hobby-plan-subscription-fee-waived)

Railway waives the monthly Hobby plan subscription fee for a small set of active builders on the platform.

Eligibility is automatically assessed based on several factors, including your usage on the platform, your GitHub account, and more. If you qualify, you will be notified in the Dashboard or when you upgrade to the Hobby plan. If you do not qualify, you will not be eligible for the waiver.

This is a fully automated process, and Railway does not respond to requests for waiver.

### [I prefer to prepay. Is that possible?](https://docs.railway.com/pricing/plans\#i-prefer-to-prepay-is-that-possible)

New Hobby and Pro subscriptions require a [credit card](https://docs.railway.com/pricing/faqs#what-payment-methods-are-accepted). If you already prepay for Hobby, you can use your remaining credits.

### [What happens if I use credits as a payment method and my account runs out of credits?](https://docs.railway.com/pricing/plans\#what-happens-if-i-use-credits-as-a-payment-method-and-my-account-runs-out-of-credits)

When your prepaid Hobby balance runs out, Railway cancels your subscription and stops your workloads. To resume, subscribe to Hobby or Pro with a credit card.

### [Why was I charged for a partial month of usage?](https://docs.railway.com/pricing/plans\#why-was-i-charged-for-a-partial-month-of-usage)

Railway has an automated system in place which can result in a partial amount of your bill being charged to your payment method, earlier in the billing cycle.

This is intended to ensure that your account remains in good standing, and helps us to mitigate risk and fraud.

* * *