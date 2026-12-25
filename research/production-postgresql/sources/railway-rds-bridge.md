Source: https://docs.railway.app/tutorials/bridge-railway-to-rds-with-tailscale
Title: Create a Bridge from Railway to AWS RDS with Tailscale
Fetched: 2026-12-25T00:26:49.272Z

[Storage](https://railway.com/guides/topics/storage) [Networking](https://railway.com/guides/topics/networking)

# Create a Bridge from Railway to AWS RDS with Tailscale

Learn how to securely access your AWS RDS database from Railway using a Tailscale subnet router.

RailwayJan 29, 2026Updated Nov 24, 20266 min read

[**How can you privately send traffic from Railway to RDS?**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#how-can-you-privately-send-traffic-from-railway-to-rds)

In this tutorial, you will set up a Tailscale bridge to AWS RDS. This creates a secure tunnel between your Railway services and your AWS RDS database instances. This allows you to connect to your RDS databases privately without exposing traffic to the public internet.

[**Objectives**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#objectives)

In this tutorial, you will:

1. Deploy a Tailscale subnet router EC2 instance
2. Set up split DNS for domain resolution
3. Verify and test connectivity to your RDS instance
4. Route traffic from Railway to RDS using Railtail

This tutorial is in depth, so if it's your first time using Tailscale or setting up a bridge to your RDS instance, every detail is covered!

[**Prerequisites**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#prerequisites)

1. You will need an [AWS IAM access key or IAM Role](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_access-keys.html) to stand up resources with Terraform or OpenTofu.

**NOTE:** While you can just put these secrets in a `~/.aws` folder or a `terraform.tfvars` file, it's a good practice to avoid putting secrets on disk unencrypted. If you have 1Password, you can use [1Password Secret References](https://developer.1password.com/docs/cli/secret-references/) so that your secrets are never stored permanently on disk. This is especially important to prevent AI tools from reading your keys and as an extra layer of protection from committing secrets to your git repositories.

2. You'll need to install [Terraform](https://developer.hashicorp.com/terraform/tutorials/aws-get-started/install-cli) or [OpenTofu](https://opentofu.org/docs/intro/install/).

3. You will need to generate a new ssh key that can be used to provision the AWS Instance.

4. You will need a [Tailscale account](https://tailscale.com/) and have [Tailscale installed](https://tailscale.com/kb/1347/installation) on your local machine. The free tier is generous and sufficient for this tutorial.

5. You will need to generate, store, and reference a [Tailscale Auth Key](https://login.tailscale.com/admin/settings/keys)


```
# Set your AWS credentials
export AWS_ACCESS_KEY_ID=my-access-key
export AWS_SECRET_ACCESS_KEY=my-secret-key
# Or with 1password
export AWS_ACCESS_KEY_ID=$(op read op://vault-name/aws-personal-access-key/access_key_id)
export AWS_SECRET_ACCESS_KEY=$(op read op://vault-name/aws-personal-access-key/secret_access_key)

# Generate an SSH key for the EC2 instance if you don't have one
ssh-keygen -t rsa -b 2048 -f ~/.ssh/tailscale-rds

# Set your Tailscale auth key
# terraform.tfvars
#...
tailscale_auth_key = "tskey-auth-1234567890"
# Or with 1password
tailscale_auth_key = $(op read op://vault-name/tailscale-auth-key/credential)
```

[**Generate a Tailscale auth key**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#generate-a-tailscale-auth-key)

- Head over to the [Keys](https://login.tailscale.com/admin/settings/keys) page located within the settings menu on the Tailscale dashboard.

![screenshot of the tailscale settings page](https://cms.railway.com/media/aeo-61c1f0e4d8809a21b2a6cc78d6d6d2f87d79a38f93afadc926512f2417feb9bc.png?w=768&format=webp&q=90)screenshot of the tailscale settings page

- Click **Generate auth key**.

Put in a description like "AWS RDS Subnet Router" and leave all other settings as the default.


![screenshot of the generate auth key modal in tailscale](https://cms.railway.com/media/aeo-f813db57ee5876ed7888838e7648d467ed1ae29a75f915282032ff7f59e18d3f.png?w=768&format=webp&q=90)screenshot of the generate auth key modal in tailscale

- Click **Generate key**.

Tailscale will now show you the newly generated auth key. **Be sure to copy it down, and store it in secret store (like 1Password)**.

- Click **Done**.


[**Git clone the example project**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#git-clone-the-example-project)

There is [an example project built in Terraform](https://github.com/echohack/rds-tailscale) (or OpenTofu if you prefer) to stand up all the AWS resources you'll need to test out connectivity to RDS.

```
git clone git@github.com:echohack/rds-tailscale.git
```

[**Create terraform.tfvars**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#create-terraform.tfvars)

Create a `terraform.tfvars` file to store your variables:

```
aws_account = "your-aws-account-id"
rds_password = "your-secure-rds-password"
tailscale_auth_key = "tskey-your-tailscale-auth-key"
```

**!IMPORTANT**: Make sure you update your `userlist.txt` password to the same password as your new `rds_password`.

[**Deploy**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#deploy)

Initialize and apply the Terraform configuration:

```
terraform init
terraform plan
terraform apply
```

Review the changes and type `yes` to confirm deployment.

When the deployment completes, you'll see outputs including instructions for configuring split DNS and how to run the test script to verify your deployment.

[**Configure split DNS in Tailscale**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#configure-split-dns-in-tailscale)

Split DNS allows Tailscale to resolve AWS RDS domain names using AWS DNS servers, which is required for RDS connectivity.

- Go to the [Tailscale Admin Console DNS settings](https://login.tailscale.com/admin/dns)
- Click **Add Nameserver** → Choose **Custom**

![screenshot of the nameservers dropdown in tailscale](https://cms.railway.com/media/aeo-a5b64e772f7ddc2a3cd5405e996296bc6d2ea1ad51907e50cda98832b8f72114.png?w=768&format=webp&q=90)screenshot of the nameservers dropdown in tailscale

- Enter the VPC DNS server IP: `172.16.0.2` (VPC CIDR base + 2)
- Enable **Restrict to domains**
- Enter: `us-west-2.rds.amazonaws.com` (replace `us-west-2` with your AWS region)

![screenshot of the add nameserver modal in tailscale](https://cms.railway.com/media/aeo-d0f4dec4377ceeeb21b226bf273026566cc833f3f36ab00f75d4071d60990cf6.png?w=768&format=webp&q=90)screenshot of the add nameserver modal in tailscale

- Click **Save**

[**Approve advertised subnet routes and/or enable route acceptance on your devices**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#approve-advertised-subnet-routes-and/or-enable-route-acceptance-on-your-devices)

For devices you can't install Tailscale on, you need to [approve the routes in the Tailscale admin UI](https://login.tailscale.com/admin/machines).

- You will see a `Subnets !` badge on the machine you set up. This indicates it is advertising routes but hasn't been approved.
- Click the `...` next to the machine
- Click the checkbox and click save.
- Now the `!` will be removed from the `Subnets` badge, indicating that the advertised routes are approved.

For your local devices to access the subnet routes advertised by the subnet router, you can also enable route acceptance via the CLI:

```
tailscale set --accept-routes=true
```

[**Verify connectivity**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#verify-connectivity)

Run the verification script:

```
./verify_tailscale_routing.sh <rds_endpoint> postgres <password> rds-tailscale
```

The endpoint and other details can be found in the Terraform outputs after deployment.

If you're running into issues at this point, head down to the Troubleshooting section to help figure out what might be wrong.

[**Connect to your RDS instance**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#connect-to-your-rds-instance)

Once the verification passes, you can connect to your RDS instance directly from your local machine using standard PostgreSQL tools or any database client:

```
psql -h <rds_endpoint> -U postgres -d tailscale_test_db
```

If you've never used Tailscale before, take a moment to familiarize yourself with the `tailscale` CLI and wrap your head around what's happening here. This is fantastic! You're routing traffic privately to your RDS instance from your local machine!

Similarly, you can now use this subnet router to route traffic from other devices in your Tailnet, including as a way to create a bridge between networks. Now you're ready to connect your Railway services! Let's do that next.

[**Deploy railtail into your project**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#deploy-railtail-into-your-project)

Railtail is a project that will forward SOCK5 traffic to RDS, because right now Railway containers don't allow privilege escalation. This way you can use private IPv6 networking to Railtail and forward your traffic privately to your AWS Subnet Router, which will then route to RDS.

- In a project where you want to bridge services privately to RDS, click the Create button in the upper right corner. Then select Template -> Type in RailTail.

You will need four variables to deploy Railtail and start bridging traffic to your RDS instance:

- **LISTEN\_PORT**: This is the port that Railtail listens on to forward traffic. We like `41641`, which is Tailscale's default UDP port for making peer-to-peer connections.
- **TARGET\_ADDR**: The target address that Railtail will forward traffic to. In this case it should be `tailscale-test-db.<subnet>.<region>.rds.amazonaws.com`. You can grab this from the output of the terraform run you did earlier, or in the AWS console.
- **TS\_AUTH\_KEY**: The tailscale auth key you set up earlier. In the format: `tskey-auth-0123456789`
- **TS\_HOSTNAME**: The friendly DNS name you can reference in your Tailnet. You can name this whatever you want. `railtail` or `railtail-project-name` is a good name here.

Click **Deploy Template**.

[**Bridge traffic to RDS**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#bridge-traffic-to-rds)

Now you can connect any service to your RDS backend. Add a variable to your connecting Service like: `DATABASE_URL="postgresql://USERNAME:PASSWORD@${{railtail.RAILWAY_PRIVATE_DOMAIN}}:${{railtail.LISTEN_PORT}}/postgres"`

That's it! Now you're bridging traffic privately from Railway to RDS.

![screenshot of railtail](https://cms.railway.com/media/aeo-d37408dc562aa657fa5d6c2721661e6b027fb64d0298519f49c1020b5f717532.png?w=768&format=webp&q=90)screenshot of railtail [**Cleanup**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#cleanup)

When you're done with the tutorial, and so that AWS doesn't charge you money while your instances sit idle, you can destroy the resources you created automatically with:

```
terraform destroy -auto-approve
```

[**Troubleshooting**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#troubleshooting)

If you encounter issues with connectivity check the `verify_tailscale_routing` script included with the repository. You may be encountering:

1. **DNS Resolution**:

- Verify split DNS configuration in Tailscale.
- Check that the correct AWS DNS server IP is being used.

2. **Route Acceptance**:

- Ensure subnet routes are being advertised by the subnet router and that you've approve those routes in the Tailscale Admin Console.
- Verify your client is accepting routes with `tailscale status`.

3. **Database Connection Failures**:

- Check security group rules to ensure the subnet router can access RDS.
- Confirm you're using the correct credentials. (!IMPORTANT `manage_master_user_password = false` must be set or else the RDS module will ignore using your set password)

4. **Subnet Router Issues**:

- Check that IP forwarding on is enabled with `cat /proc/sys/net/ipv4/ip_forward`.
- Verify Tailscale is running with `sudo systemctl status tailscaled`.

[**Additional resources**](https://railway.com/guides/bridge-railway-to-rds-with-tailscale#additional-resources)

- [Tailscale: Subnet Routers](https://tailscale.com/kb/1019/subnets)
- [Tailscale: AWS RDS](https://tailscale.com/kb/1235/rds-aws/)
- [Tailscale: High Availability](https://tailscale.com/kb/1115/high-availability)
- [AWS RDS PostgreSQL](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_PostgreSQL.html)
- [PgBouncer Documentation](https://www.pgbouncer.org/usage.html)
- [RDS Parameter List](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Appendix.PostgreSQL.CommonDBATasks.Parameters.html)
- [Terraform AWS VPC Provider](https://registry.terraform.io/modules/terraform-aws-modules/vpc/aws/latest)
- [Terraform AWS RDS Module Provider](https://registry.terraform.io/modules/terraform-aws-modules/rds/aws/latest#input_parameters)
- [Tailscale Site-to-Site VPN Example (Terraform)](https://github.com/tailscale/terraform-aws-tailscale-site2sitevpn/tree/main)
- [Set Up a Tailscale Forwarder on Railway](https://railway.com/guides/set-up-a-tailscale-forwarder)