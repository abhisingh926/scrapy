#!/bin/bash

# Navigate to the script's directory
cd "$(dirname "$0")"

# Check if the virtual environment exists
if [ ! -d "venv" ]; then
    echo "Virtual environment 'venv' not found! Make sure it is created first."
    exit 1
fi

# Activate the virtual environment
source venv/bin/activate

# Run the python script
echo "Starting West Elm scraper..."
python scrape_westelm.py
