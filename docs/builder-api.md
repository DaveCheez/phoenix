# Builder catalogue, quote, and basket transfer

Accepted locally on 30 November 2026. Not merged. Production mapping and
live verification are still pending. No production rows are included.

This is the contract for the van builder. Prices stay on the existing product
and option records. The builder does not create an order and does not submit
one. Checkout still uses `POST /api/orders/`.

Only published vehicle families and choices are returned. Other families are
omitted until they have their own mapping. A choice applies only to the
wheelbases and roof variants linked to it. Nothing is inferred from product
names.

The confirmed mapping is Mercedes Sprinter, 2006–2018, wheelbases `mwb` and
`lwb`. It has no roof variant. The side ladder is available only when the
selection also has one of its compatible roof racks and the side steps.
Those racks are `retro-roof-rack` and `trailblazer-roof-rack`. One choice is
allowed for each mounting area: `roof`, `left_rear_door`, `right_rear_door`,
`steps`, and `side_ladder`.

`illustration_key` identifies the drawing. It is not the product name.

## Catalogue

`GET /api/builder/catalogue/`

No guest bearer. The response lists published vehicles, their wheelbases,
roof variants, and choices. Each choice includes `product_slug`, `base_price`,
`mounting_area`, `illustration_key`, the wheelbases it fits, and the existing
option groups. Option `id` values are the same ids used by `POST /api/cart/add/`.
`base_price` and `price_adjustment` are copied from those catalogue rows.

`prerequisites` is a list of groups. Every group must be satisfied by at least
one of its `choice_slugs`. Groups are alternatives inside the group and
requirements across groups.

## Quote

`POST /api/builder/quote/`

No guest bearer. This does not create a basket or an order.

```json
{
  "vehicle_slug": "sprinter-2006-2018",
  "wheelbase": "lwb",
  "roof_variant": null,
  "lines": [
    {"choice_slug": "retro-roof-rack", "option_ids": [1], "quantity": 1}
  ]
}
```

Omit `roof_variant` when the vehicle has none. `quantity` defaults to 1.
Any price, total, customer, or payment field is `400 BUILD_REQUEST_INVALID`.

Success is `200` with `success`, the vehicle make, model, years, wheelbase
label, priced `lines`, `full_total`, `currency`, and `build_review_token`.
The token is an opaque digest of this priced selection. It is not a
credential. `Cache-Control` is `no-store`.

`400 BUILD_NOT_AVAILABLE` means the vehicle, wheelbase, roof, or choice is
not a published combination. `400 BUILD_DEPENDENCY` means a prerequisite is
missing; `invalid` lists the choice and the missing groups. `400
BUILD_EXCLUSION` means two choices cannot be fitted together. Option errors
use the existing cart option codes.

## Add the reviewed build

`POST /api/cart/add-build/`

Uses the same application credential, shopper address, and guest bearer as
the other cart writes. `Idempotency-Key` is required and uses the existing
8 to 80 character rule. The body is the quote body plus `build_review_token`.

The first success validates the selection, including choices already in the
basket, adds every requested line, stores the vehicle on that basket, and
records the outcome. Those writes commit together. Existing lines that are
not part of the conflict stay in the basket. The response does not include
the basket; refetch `GET /api/cart/`.

Success is `201` the first time and `200` for a replay. Both return the
recorded outcome: `vehicle_slug`, `wheelbase`, `roof_variant`, priced
`lines`, `full_total`, and `currency`. A replay does not add the lines
again. That includes a replay after the order flow has cleared the basket.

The same key with a different selection is `409 IDEMPOTENCY_CONFLICT`.
A stale token is `409 BUILD_CHANGED`. A different vehicle or wheelbase from
builder lines already in the basket is `409 BUILD_VEHICLE_CONFLICT`; nothing
is added or removed. A missing token is `400 BUILD_REVIEW_REQUIRED`.

`cart.builder` is `null` unless the basket still contains builder lines.
When present it is the server-owned vehicle:

```json
{
  "vehicle_slug": "sprinter-2006-2018",
  "vehicle_name": "Mercedes Sprinter",
  "make": "Mercedes",
  "model": "Sprinter",
  "year_from": 2006,
  "year_to": 2018,
  "wheelbase": "lwb",
  "wheelbase_label": "LWB",
  "roof_variant": null
}
```

Checkout prefills from those fields. `POST /api/orders/` must send the same
make, model, wheelbase label, and a year inside that range. A different
vehicle is `409 BUILD_VEHICLE_MISMATCH` and no order is stored.

Before creating an order, the current builder lines are checked again. If a
required choice was removed, the response is `409 BUILD_INCOMPLETE` with
`invalid`, and no product is added back. Ordinary baskets are unchanged.
Builder lines become normal order items. Deposit arithmetic, unpaid status,
basket clearing, and `GET /api/orders/` stay as they are.

Migration `builder.0001_builder_mapping` adds the mapping and basket-link
tables. It inserts no products, prices, families, or choices. Existing carts
and orders are not rewritten. There is no new payment status and no new
setting. A basket without builder lines still checks out exactly as before,
so this backend can be deployed before the frontend.

`seed_builder_local_demo` writes the labelled local Sprinter rows and refuses
every database except `local-unpaid-order.sqlite3`. Do not run it in
production.

## Production mapping

Create the live mapping in Django admin after the migration. There is no
production import command and this repository contains no production product
ids.

- Vehicle families: make, model, year range, and published.
- Wheelbases, on that family: code and the checkout label.
- Roof variants, only when that family has one.
- Builder choices: slug, the existing product, mounting area, illustration
  key, linked wheelbases, roof variants, and published. The price stays on
  that product and its options.
- Builder prerequisites: rows in one group are alternatives. Every group is
  required. The confirmed Sprinter side ladder needs one compatible roof rack
  and the side steps. Do not copy that rule onto another family.
- Builder exclusions: only for a pair in different mounting areas. One choice
  per area is already rejected.

The accepted drawings recognise these illustration keys: `roof-retro`,
`roof-trail`, `spare-wheel`, `wheel-carrier-ladder`, `rear-ladder`,
`storage-box`, `cargo-panel`, `steps`, and `side-ladder`.

The owner still has to name each live product, its options, and the real
fitment. Unpublished families and choices are omitted. An empty catalogue
leaves the builder page with no vehicles.

The frontend shows `/build` and the homepage card only when
`NUXT_PUBLIC_BUILDER_ENABLED` is `true`. Leave it unset until a published
mapping exists. `NUXT_PUBLIC_CHECKOUT_ENABLED` and
`NUXT_PUBLIC_ORDER_SUBMISSION_ENABLED` are unchanged, and the Stripe
publishable key stays empty.
