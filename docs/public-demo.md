# Public interactive demo

This is a separate, read-only Streamlit app. It opens from a small committed JSON snapshot,
not PostgreSQL, Redpanda, the model binary, or the original dataset. Visitors can change a
threshold and see a precomputed cost comparison, but they cannot submit transactions or
change the production model. The snapshot is an **offline historical simulation on synthetic
2020 transactions**; it is not a live payment feed or evidence of realized savings.

## Run locally

Use Python 3.12 and a virtual environment. The dedicated requirements file deliberately omits
the heavyweight pipeline dependencies:

```powershell
python -m pip install -r demo/requirements.txt
python -m streamlit run demo/streamlit_app.py
```

```bash
python -m pip install -r demo/requirements.txt
python -m streamlit run demo/streamlit_app.py
```

To regenerate the snapshot after retraining, use the full local environment with the validated
CSV files, trusted model bundle, and private `.env` present. The builder checks dataset and
model SHA-256 hashes, row counts, ROC AUC, average precision, and benchmark costs before it
writes any public JSON. Never upload those private/local inputs to the hosted app.

```powershell
python -m scripts.build_public_demo_snapshot
python -m pytest tests/test_public_demo.py
```

```bash
python -m scripts.build_public_demo_snapshot
python -m pytest tests/test_public_demo.py
```

The main benchmark uses the trained category-specific policy. The slider is a **different,
illustrative single-threshold policy** over the same 555,719 held-out transactions. Its verify
threshold follows the decline threshold at 55%; therefore its dollar totals need not equal the
headline benchmark. The public example is a synthetic test-row explanation with identifiers
and location removed. Feature drivers are model explanations, not proof that a purchase is fraud.

## Publish on Streamlit Community Cloud

1. Review `demo/data/snapshot.json` and the tests, then commit and push only the demo code,
   snapshot, and documentation. Do **not** commit `.env`, `dataset/`, or `models/*.joblib`.
2. Sign in to [Streamlit Community Cloud](https://share.streamlit.io/) with GitHub and create
   a new app from `Sarthak2661/Lossguard`.
3. Select branch `main` (or the branch containing the demo), and set the entrypoint to
   `demo/streamlit_app.py`. Streamlit Cloud finds `demo/requirements.txt` beside that entrypoint.
4. Choose a short custom app URL such as `lossguard-demo` if available, deploy, then open the
   public link in a private browser window. Verify that the page loads, the slider changes the
   dollar cards, and the GitHub/model-card links work.
5. Put that link at the top of the README and on your resume. The main operational dashboard
   still runs locally; only this read-only trial run is public.

No Streamlit secrets, API keys, database, or Docker services are required on Community Cloud.
If the deployment shows a dependency error, confirm the app entrypoint and the dedicated
requirements file were pushed together. Streamlit's official guides cover
[deployment](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
and [dependency-file placement](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies).
