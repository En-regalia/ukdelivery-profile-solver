Postcode and map data downloaded from ONS Open Geography portalx (https://geoportal.statistics.gov.uk/)
How to run
----------
Open a terminal in this folder (the one with main.py) and run:
    python main.py
Pick 1 for a full run (depot assignment, matrix, anneal, sweep, planning estimate),
2 for a reduced run, 3 to consolidate the raw data in data/raw.
.env and settings.toml stay in this folder.

The app (a window in your browser, instead of the terminal menu)
----------------------------------------------------------------
Once:   pip install -r requirements.txt        (adds streamlit)
Start:  double-click Start_app.bat, or in this folder run   streamlit run app.py
It opens at http://localhost:8501 in your browser. It runs on this computer only and sends nothing
anywhere. Close the black window to stop it. No .exe is needed.
Pages:
  Run       pick Full run, Reduced run or Consolidate, choose the files and options, press Start and
            watch the log. One job at a time; it keeps running if you change page.
  Runs      every Run_ folder (RUN_OUTPUT_DIR, R_OUTPUT_DIR, P_OUTPUT_DIR), its run_info.txt and workbooks.
  Results   for one run: the customer report's summary (read from Customer_report_<stamp>.xlsx),
            Spread and fill (the same day before and after side by side: route footprints, vehicles
            per postcode district, fill per vehicle against the target band, drops by km from depot,
            for a quiet, typical and peak day or any day; data in the run's Plan/Spread folder),
            day maps per depot with that day's routes listed beside the map, the postcode-area map
            by depot (with the changes by stage when closing in stages), the anneal and sweep
            day pattern maps, example routes, the working detail, Orders with new depot (the
            orders file given back, every row and column, with each order's new delivery depot,
            day and date under the run's plan, made after the run into its Orders_export folder),
            and Export (the whole run folder as a zip; the files are unchanged).
  Scenarios what-if runs on a run's plan, one tab each:
            Volume reduction: make the reduction scenarios (e.g. 10, 15 and 20%) and compare the
            options: vehicles saved, route km, weight removed, by depot, with each option's customer
            report and a button to rerun the whole plan on its reduced orders file.
            Order merging: with fewer delivery days, one customer's orders on the same planned day
            become one delivery. Compares the plan with orders as placed against orders merged: drops,
            part pallets, pallet spaces, fill, vehicles needed and route km ([merging] in settings.toml).
  Pallet network  average pallet network charge per delivery from the actual pallet network orders
            (vehicleName), a suggested customer tariff for paid deliveries (oversized, Euro and small
            pallet, single box) with the admin fee as its own line ([pallet_tariff] in settings.toml),
            the same for the orders a run's plan sends by pallet network, and Export to Excel.
  Compare   two runs side by side (same figures as Reduction_comparison).
  Settings  edit settings.toml (checked before saving, old copy kept) and see the .env paths.

Without questions (what the app runs; also handy from the terminal):
    python main.py full --matrix built [--skip-assignment] [--plan-source sweep]
    python main.py reduced data/volume_reduction/20Rand_11-30_14-05.csv [--baseline <run folder>]
    python main.py consolidate [--raw <file in data/raw>]
    python main.py merging --plan <run folder>/Sweep [--matrix built]
    python main.py scenario --plan <run folder>/Sweep [--matrix built] [--pcts 10,15,20]
    python main.py orders <run folder> [--orders <orders csv>] [--plan-source sweep]
If a path in .env does not exist (for example one still pointing at the old Python_project folder),
the app lists it in the sidebar; update .env to the project folder.
