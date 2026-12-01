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
            day maps per depot with that day's routes listed beside the map, the postcode-area map
            by depot (with the changes by stage when closing in stages), example routes, the
            working detail, and Export (the whole run folder as a zip; the files are unchanged).
  Compare   two runs side by side (same figures as Reduction_comparison).
  Settings  edit settings.toml (checked before saving, old copy kept) and see the .env paths.

Without questions (what the app runs; also handy from the terminal):
    python main.py full --matrix built [--skip-assignment] [--plan-source sweep]
    python main.py reduced data/volume_reduction/20Rand_11-30_14-05.csv [--baseline <run folder>]
    python main.py consolidate [--raw <file in data/raw>]
