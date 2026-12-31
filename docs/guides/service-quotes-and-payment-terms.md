# Service quotes and optional payment terms

Use the structured assignment planner to prepare a quote for review. The examples here use fictional prices and taxes. No payment is collected. Confirm the terms with the business owner first. The training form uses the existing mentor permissions. It does not enforce a separate owner sign-off.

## Teach a payment option

1. Open the employee’s Training panel and enter a lesson explaining when the rule applies.
2. Expand **Applies to and output format** and select **Document** only. Enable the payment option.
3. Enter the method key (for example `credit_card`), currency, exact eligible categories, maximum and threshold. Select whether the fee starts at or above the threshold, or strictly above it. Enter a percentage such as 1 for 1%.
4. Check the example including tax and freight. Review the terms and confirm the lesson. Check the saved summary in the teaching journal.
5. Request a new document quote with known line categories. A single applicable policy in the quote currency can appear automatically as an option. Missing categories never qualify. With multiple policies the structured caller must specify a method.

To correct a rule, edit the original teaching point and review the change. If someone else edited the lesson, reopen the current revision before retrying. Earlier quotes retain the terms they used. A fee example is an illustration and never authorizes a payment.

## Quote a repair

For a technician working 2.5 hours at CAD 120 per hour, travel at CAD 80 per trip and two seals at CAD 60 each, the subtotal is CAD 500. With a supplied 13% tax on all three lines and zero freight the total is CAD 565.

Give each line an item ID, quantity, selling unit, unit price, price basis, currency and category. For services, use an explicit service category and a rate or contract basis. A visit or fixed job uses a quantity of one. Keep the rate unit consistent with the selling unit. Supply pack size for parts. If a shop has a minimum call-out time or a travel zone, confirm the billable quantity and applicable rate first.

Set the document tax explicitly. Use a rate as a decimal fraction, a confirmed amount, or an explicit exemption. A line can override a document rate with its own tax descriptor. For a tax-inclusive price use `{"basis":"rate","rate":"0.13","inclusive":true}`. Check the calculation receipt for extracted tax and net amounts. Confirm whether freight is taxable before preparing the quote.

### Show how freight affects tax

For a structured quote, put the confirmed treatment in `calculation.tax`. Omit `freight_taxable` to keep the existing calculation, which excludes freight from the ordinary rate calculation. Use a JSON boolean when the business has made the choice explicit.

| Fictional terms for CAD 475 in work and parts plus CAD 25 freight | Tax on work and parts | Tax on freight | Total |
| --- | ---: | ---: | ---: |
| `{"basis":"rate","rate":"0.13","freight_taxable":true}` | 61.75 | 3.25 | 565.00 |
| `{"basis":"rate","rate":"0.13","freight_taxable":false}` | 61.75 | 0.00 | 561.75 |

With `true`, Atom applies the exclusive document rate to the rounded freight charge and rounds the freight tax separately. Check `calculation_receipt.tax.freight_tax` before approving the total. Any eligible card fee uses the resulting total, including tax and freight. The example rate is illustrative.

Use this option only for structured quotes with confirmed terms. A fixed tax amount, inclusive document tax, or exemption cannot be combined with `true`. Leave the setting out of margin calculations and quotes bound to compiled terms. If the business needs a different rate for freight or the treatment is unclear, ask the reviewer to confirm the amounts before using the quote.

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
