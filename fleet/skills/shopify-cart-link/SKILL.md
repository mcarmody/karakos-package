---
name: shopify-cart-link
description: "Buy from a Shopify store by handing the principal a cart link that opens checkout on their phone. Use first for any non-Amazon store purchase, before Link."
---

# Shopify cart link: the buy flow for non-Amazon stores

Link spend requests stall at the Link-app approval step, so this is the flow for buying from
non-Amazon stores.

## Order of preference

1. **Amazon:** `bin/order.py` (unchanged).
2. **Any other store:** try a cart link first. Most small and mid-size online stores run on Shopify.
3. **Link (`bin/pay.py`, the `create-payment-credential` skill):** only when the store is not Shopify and the
   principal asks for it. Its approval step has not completed once in live use, so do not offer it as the
   default until that is fixed.

## Steps

1. Find the product page URL. A link with `?variant=<id>` already names the variant.
2. Run:

       bin/cart-link.py '<product url>' --variant '<color>' --variant '<size>' [--qty N]

   Each `--variant` is text the variant title must contain (case-insensitive). The script reads the store's
   public `/products/<handle>.js`, picks exactly one in-stock variant, builds `https://<store>/cart/<id>:<qty>`
   and checks that it answers 302 to a checkout.
3. Exit 2 means no match, more than one match, or sold out; it lists every variant with price and stock. Pick
   with another `--variant`, or ask the principal which one when the choice is theirs. Exit 3 means the store
   is not Shopify or the link does not open a checkout: send the product page instead.
4. Send the principal the link, in the channel they asked in, with product, variant, quantity and price as
   the script printed them. Say they pay at checkout (Shop Pay, Google Pay or a card) and that nothing is
   ordered until they do. No payment ask is needed: the agent spends nothing.
5. Placing the order is the principal's step. Do not report it ordered until a confirmation email arrives
   (search the principal's mail for the store's order confirmation).

## Limits

- Read-only: the script never logs in, pays or touches the payments ledger.
- Discount codes: append `?discount=<CODE>` to the link.
- Several items: `https://<store>/cart/<id1>:<qty1>,<id2>:<qty2>` works too; run the script once per item and
  join the `<id>:<qty>` parts.
