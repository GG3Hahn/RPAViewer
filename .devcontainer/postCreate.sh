#!/bin/sh
sudo apt update
sudo apt install -y libgtk-3-dev # required to build the wxPython wheel
pip install -r requirements.txt
pip install pyinstaller