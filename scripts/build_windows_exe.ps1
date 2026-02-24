$ErrorActionPreference = 'Stop'

python -m pip install --upgrade pip
python -m pip install pyinstaller

pyinstaller --noconfirm --clean --onefile --name EquipmentIncidentSystem ticketing_windows.py

Write-Host "Built: dist/EquipmentIncidentSystem.exe"
