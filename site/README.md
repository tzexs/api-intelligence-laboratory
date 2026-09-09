# The public site

One file, no build step, no dependency on the application. `index.html` is the
whole thing: styles inline, no framework, no fonts fetched, nothing to install.
Open it in a browser and it is the page.

**Why it lives here, and when it should stop.** A marketing site usually ends
up in a repository of its own: it changes on a different rhythm from the
product, it is often written by people who do not run the tests, and nobody
wants a comma in a headline to queue a CI run that takes an hour. None of that
is true yet — there is one person, and one comma. Keeping it here means one
clone, one review, one place to look.

It is written so that moving out costs nothing when those reasons appear. The
page reads nothing from the database, knows nothing about tenants or roles,
and imports nothing from `lab/`. Copy the directory into its own repository,
or point a static host at it, and it keeps working.

**Where the buttons go.** `Log in` and `Sign up` both point at the platform's
own front door, which is the application's root. Set it once:

```html
<body data-app="https://app.example.com">
```

Left unset it points at `http://localhost:8765`, which is what the README's
`bin/serve` gives you — so the page works out of the box on a laptop and is one
attribute away from working in front of customers.

**What the page may say.** Every claim on it is something the product does
today. That is not modesty; it is the same rule the instrument itself follows —
a guess must never be indistinguishable from a fact — and a landing page is
exactly where that rule is easiest to break. The price is the one in Proposal
0017 §2. If a sentence here stops being true, it is a bug of the same kind as a
wrong number on a screen.
