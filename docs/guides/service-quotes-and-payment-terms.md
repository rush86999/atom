# Service quotes and optional payment terms

Use the structured assignment planner to prepare a quote for review. The examples here use fictional prices and taxes. No payment is collected. This guide describes the backend contract. A business owner still needs to approve the terms and supply them through the assignment’s teaching snapshot.

## Quote a repair

For a technician working 2.5 hours at CAD 120 per hour, travel at CAD 80 per trip and two seals at CAD 60 each, the subtotal is CAD 500. With a supplied 13% tax on all three lines and zero freight the total is CAD 565.

Give each line an item ID, quantity, selling unit, unit price, price basis, currency and category. For services, use an explicit service category and a rate or contract basis. A visit or fixed job uses a quantity of one. Keep the rate unit consistent with the selling unit. Supply pack size for parts. If a shop has a minimum call-out time or a travel zone, confirm the billable quantity and applicable rate first.

Set the document tax explicitly. Use a rate as a decimal fraction, a confirmed amount, or an explicit exemption. A line can override a document rate with its own tax descriptor. For a tax-inclusive price use `{"basis":"rate","rate":"0.13","inclusive":true}`. Check the calculation receipt for extracted tax and net amounts. The ordinary line-item rate path excludes freight from taxable goods. Confirm freight treatment before using that path.

## Distinguish charges from payment options

Use `calculation.fees` for charges already agreed on. A fixed taxable call-out fee can be represented by `{"name":"Call-out","amount":"50","taxable":true}`. An included fee uses `included: true` and adds nothing. Give each fee a unique name. Percentage fees require a basis. Pre-tax percentages apply to the net line subtotal. Post-tax percentages apply to that subtotal plus pre-tax charges, tax and freight. A post-tax fee must specify `taxable: false`. A flat amount on the same descriptor is added once.

For a conditional payment option, set `calculation.payment_method` to the method key. Put the policy under `teaching_snapshot.output_requirements.payment_policies`. The example below allows a service business to offer a card option for a mixed repair.

```json
{
  "credit_card": {
    "id": "example-repair",
    "revision": 1,
    "method": "credit_card",
    "currency": "CAD",
    "allowed_categories": ["service", "parts"],
    "fee_from": "500",
    "fee_rate": "0.01",
    "max_total": "2000"
  }
}
```

The Word estimate keeps the CAD 565 base quote and offers a CAD 5.65 fee for a card total of CAD 570.65. A parts-only policy makes the same option unavailable. Every line must qualify. Never infer eligibility from the description or split a mixed order automatically.

Use exactly one threshold. `fee_from` includes the boundary and `fee_above` excludes it. Compare both thresholds and the inclusive maximum with the full rounded quote including tax and freight before the optional fee. Apply the rate once to the whole qualifying amount. The optional fee has no additional tax calculation. Policies needing another basis, currency conversion or a separate tax on the surcharge require review.

Inspect `calculation_receipt.payment_option` for eligibility, reason, base, fee, final total, category evidence and policy version. A requested payment option and separate explicit fees cannot currently be combined. Enhanced tax and fee rules with a compiled term receipt or gross margin also require review. Do not remove an evidence requirement to force a total.
