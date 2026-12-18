# The Stripe side, kept in code (docs.stripe.com/terraform) so the sandbox
# and the live account get the same catalog from the same file. Which
# account this lands in depends only on the key in STRIPE_API_KEY.

locals {
  plans = {
    month = var.monthly_price_cents
    year  = var.yearly_price_cents
  }
  # One price per tool and plan: "checklist_month", "checklist_year", ...
  tool_prices = {
    for pair in setproduct(keys(var.tools), keys(local.plans)) :
    "${pair[0]}_${pair[1]}" => { tool = pair[0], plan = pair[1], amount = local.plans[pair[1]] }
  }
}

# Each tool is its own product, so a person can hold, cancel or be refunded
# for one tool without touching the others (#232).
resource "stripe_product" "tool" {
  for_each    = var.tools
  name        = "Setsuna ${each.value}"
  description = "Access to the ${each.value} tool at setsunaya.com"
  metadata    = { tool = each.key }
}

# Stripe prices can't change amount: a new amount makes a new price, and the
# lookup key moves over to it. People already subscribed keep their price.
resource "stripe_price" "tool" {
  for_each            = local.tool_prices
  product             = stripe_product.tool[each.value.tool].id
  currency            = "usd"
  unit_amount         = each.value.amount
  lookup_key          = each.key
  transfer_lookup_key = true
  nickname            = "${var.tools[each.value.tool]} ${each.value.plan == "month" ? "monthly" : "yearly"}"
  metadata            = { tool = each.value.tool, plan = each.value.plan }

  recurring {
    interval = each.value.plan
  }
}

# Tiers: one product per tool count ("any two tools"), used when someone
# picks that many tools in one checkout. Set in TFVARS_BILLING; none by default.
locals {
  tier_prices = {
    for pair in setproduct(keys(var.tiers), keys(local.plans)) :
    "${pair[0]}_${pair[1]}" => {
      tier   = pair[0], plan = pair[1]
      amount = pair[1] == "month" ? var.tiers[pair[0]].month_cents : var.tiers[pair[0]].year_cents
    }
  }
}

resource "stripe_product" "tier" {
  for_each    = var.tiers
  name        = "Setsuna tools, any ${each.key}"
  description = "Access to ${each.key} tools at setsunaya.com"
  metadata    = { tier = each.key }
}

resource "stripe_price" "tier" {
  for_each            = local.tier_prices
  product             = stripe_product.tier[each.value.tier].id
  currency            = "usd"
  unit_amount         = each.value.amount
  lookup_key          = "tier_${each.key}"
  transfer_lookup_key = true
  nickname            = "Any ${each.value.tier} tools ${each.value.plan == "month" ? "monthly" : "yearly"}"
  metadata            = { tier = each.value.tier, plan = each.value.plan }

  recurring {
    interval = each.value.plan
  }
}

# 1:1 tech help sessions: invoiced by hand from the Dashboard
# (Invoices -> Create invoice -> pick this product). Stripe hosts the invoice
# page and sends the reminders.
resource "stripe_product" "tech_help" {
  count       = var.tech_help_price_cents == null ? 0 : 1
  name        = "Tech help session"
  description = "One 1:1 tech help session"
  metadata    = { kind = "tech_help" }
}

resource "stripe_price" "tech_help" {
  count               = var.tech_help_price_cents == null ? 0 : 1
  product             = stripe_product.tech_help[0].id
  currency            = "usd"
  unit_amount         = var.tech_help_price_cents
  lookup_key          = "tech_help_session"
  transfer_lookup_key = true
  nickname            = "Tech help session"
}

# Stripe tells the billing lambda about checkouts and subscription changes.
# The lambda only reads which object changed and fetches it fresh, so these
# are all it needs.
resource "stripe_webhook_endpoint" "billing" {
  url         = "${aws_apigatewayv2_api.billing.api_endpoint}/stripe/webhook"
  description = "Setsuna billing lambda (infra/billing)"
  # Same version as the lambda's Stripe library (stripe==17.2.0).
  api_version = "2026-12-16.endive"
  enabled_events = [
    "checkout.session.completed",
    "checkout.session.async_payment_succeeded",
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
  ]
  metadata = { stack = "infra/billing" }
}

# The customer portal, linked from the welcome email: receipts, card
# changes, and cancelling at the end of what's paid for. No switching plans
# there, so a subscription keeps the tools and plan picked on /join.
resource "stripe_billing_portal_configuration" "billing" {
  name               = "Setsuna tools"
  default_return_url = var.site_url

  business_profile = {
    headline = "Your Setsuna tools"
  }

  features = {
    invoice_history = {
      enabled = true
    }
    payment_method_update = {
      enabled = true
    }
    customer_update = {
      enabled         = true
      allowed_updates = ["name", "address"]
    }
    subscription_cancel = {
      enabled            = true
      mode               = "at_period_end"
      proration_behavior = "none"
    }
  }
}
