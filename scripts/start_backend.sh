#!/bin/bash
echo "Starting Train IVR Backend Server..."
echo ""
cd "$(dirname "$0")/../backend"
python3 -m uvicorn main:app --reload

