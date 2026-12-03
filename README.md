### papl

papl

### Metal price increase notifications

The app watches updates to selling `Item Price` records. When an existing rate increases, a background job checks Quotation rows for the same Item, selling Price List, and (for customer-specific prices) Customer. An Item must have `Metal Name` (`custom_metal_name`) set to be included. Only Draft quotations are processed. Their original content is preserved and an `Invalidated Due to Metal Price Increase` flag is set; the Quotation remains Draft because ERPNext does not support cancelling a Draft document. A validation hook prevents the invalidated quotation from being submitted. Submitted and already-cancelled quotations are ignored without notification logs or changes.

Each invalidated Draft gets a `Metal Price Change Notification` audit record linked to the created Email Queue. The log is marked `Queued` only after Frappe returns a persisted Email Queue record. Configure an outgoing Email Account for customer email to work; missing configuration or customer email is recorded as a failure.

After installing or upgrading the app, run `bench --site <site> migrate`. Set the **Metal Name** field on each metal Item and make sure customer email addresses and outgoing Email Account settings are configured. The worker must be running for queued processing. Invalidation and its audit record are committed by the background job; Frappe's email queue is created in that transaction and processed separately.

Manual verification: increase the rate on an existing selling Item Price for a configured metal Item, then verify that matching Draft quotations receive the invalidation flag and notification log, and that an Email Queue record is created. Confirm submitted and already-cancelled quotations remain unchanged and have no notification logs.

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch develop
bench install-app custom_app
```

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/custom_app
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade

### CI

This app can use GitHub Actions for CI. The following workflows are configured:

- CI: Installs this app and runs unit tests on every push to `develop` branch.
- Linters: Runs [Frappe Semgrep Rules](https://github.com/frappe/semgrep-rules) and [pip-audit](https://pypi.org/project/pip-audit/) on every pull request.


### License

mit
