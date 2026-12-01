"""Streamlit Community Cloud entry point.

The UI lives in the package (src/costlint/app.py) so that `pip install "costlint[ui]"`
users can start it with `costlint ui`. This file keeps `streamlit run app.py` working
from a clone and on Streamlit Cloud.
"""

from costlint.app import main

main()
