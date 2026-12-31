---
tags:
  - smtp
  - email
  - google mail
  - aws ses
  - action
icon: material/email-outline
description: Email deliveries, their targets and templates
---
# e-Mail Notifications

## Configuration

If you have e-mail configured in Home Assistant, it will automatically get detected and an `email` delivery made available.

Its possible to override this by defining a transport or delivery in YAML and providing a custom `action` to call.

## Targets

There are several ways of supplying targets:

### Built-into the SMTP Notify configuration

The SMTP integration needs at least one recipient. Not recommended, other than as a back-up address if no other target provided.

### Supernotify Delivery

```yaml title="Supernotify Config"
supernotify:
  delivery:
      email:
        transport: email
        target:
          - joe@mcdoe.com
          - billy@weeschool.edu
```

### Supernotify Recipient

This has the advantage that e-mail addresses can be defined in one place, and you can send targeted
email notifications in automations by using the `person` entity instead.

Add each person as a recipient, under *Settings → Devices & services → Supernotify → Add recipient*, with their
**E-mail address** - see [People](people.md#adding-or-changing-a-recipient).

### On Action Call

Whatever method has been defined, you can always override it on an notification action call

```yaml title="Example Message"
  - action: supernotify.notify
    data:
        message: Something went off in the basement
        target: john@mcdoe.co.bn
```

## Example SMTP Configuration

Only 1.5% of Home Assistant users who share their data use the SMTP integration, so it is relatively
rare for people to use email notifications, despite that being the simplest, most common way to communicate.

Much of the complexity of e-mail is in receiving mail, its much simpler to send it, and lots of services on the internet to do so, some of which have free tiers for low volume.

### Google Mail

Out of the box, there's support in Home Assistant for [Google Mail Integration](https://www.home-assistant.io/integrations/google_mail). See the [Home Assistant Example](https://www.home-assistant.io/integrations/smtp/#google-mail)

### Amazon Simple Email Service

[Amazon SES](https://aws.amazon.com/ses/) is a cheap and easy to use service, with the overhead of having to set up an Amazon AWS service if you don't have one already. The free tier saves money for new AWS accounts, although you can send 1000 emails for $0.10 USD so it doesn't save all that much ( more if you send attachments like images, though only $0.12 USD per Gb at 2025 prices.)

Add the [SMTP integration](https://www.home-assistant.io/integrations/smtp/) under *Settings → Devices & services → Add integration*, with these settings:

| Setting             | Value                                                     |
|---------------------|-----------------------------------------------------------|
| Sender email        | An address verified in SES, such as `hass@myhouse.org`    |
| Host                | `email-smtp.eu-west-2.amazonaws.com`, for your AWS region |
| Port                | `587`                                                     |
| Connection security | `STARTTLS`                                                |
| Username            | Your SES SMTP user name                                   |
| Password            | Your SES SMTP password                                    |

Then add at least one recipient, such as `admin@myhouse.org`.

!!! note
    From Home Assistant 2027.1, SMTP can only be set up from the UI, and a `platform: smtp` entry under `notify:` in YAML is ignored.

Amazon have more help on how to get their SMTP set up at [Set up email sending with Amazon SES](https://docs.aws.amazon.com/ses/latest/dg/send-email.html)

!!! warning
    Amazon AWS can be a *very* cheap way of getting services like e-mail and storage with its
    pay-as-you-go serverless model, 10c a month buys a decent amount of emails.

    However, it can also be *exceedingly* expensive if abused or mis-configured.

    Follow the [Security Best Practices](https://repost.aws/knowledge-center/security-best-practices), including MFA for the main account, and giving Home Assistant
    a dedicated IAM user that can only access the services it really needs, with the account ID
    and secret key kept secure.

    Add a [budget](https://blog.thecloudengineers.com/p/aws-budgets-for-beginners-how-to) and
    [cost alerts](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/monitor_estimated_charges_with_cloudwatch.html) if you're still worried!

## Other Email Options

* [ha-smtp](https://github.com/manjotsc/ha-smtp) - custom integration for SMTP that doesn't need YAML config
* [email-notifier](https://github.com/microteq/email_notifier) - Another UI-configured alternative SMTP integration, whose `email_notifier.send` action can send to any address. [Wheemer's fork](https://github.com/Wheemer/email_notifier) adds SMTP relays without a login. Supernotify can reuse its connection, see [Reusing the Home Assistant SMTP Integration Configuration](../transports/email.md#reusing-the-home-assistant-smtp-integration-configuration)
* [MS365 Mail for Home Assistant](https://rogerselwyn.github.io/MS365-Mail/) - Microsoft based e-mail sending
* Self Hosting
    * [Mail-in-a-Box](https://mailinabox.email) - Run on your own server, including receiving mail, running own webmail service
    * [Mailu](https://mailu.io/) - Docker based self-hosted email
    * [Mailcow](https://mailcow.email/) - Docker based self-hosted email
