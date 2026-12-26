"""
Simulated offline eBay taxonomy registry (Test Fixture Only).
Provides offline fallback metadata strictly for unit tests and offline CI environments
when live eBay network or OAuth tokens are unavailable.
This file is part of the test suite and is not part of production runtime logic.
"""

from typing import Any, Dict, List, Optional

OFFLINE_CATEGORY_SUGGESTIONS: Dict[str, Dict[str, Any]] = {
    # 12 Unfamiliar categories benchmark
    "centrifuge": {
        "categoryId": "26233",
        "categoryName": "Centrifuges",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "Healthcare, Lab & Dental", "Medical & Lab Equipment", "Centrifuges"],
    },
    "water pump": {
        "categoryId": "183973",
        "categoryName": "Pumps",
        "categoryTreeNodeLevel": 3,
        "path": ["Business & Industrial", "Hydraulics, Pneumatics, Pumps & Plumbing", "Pumps"],
    },
    "pump": {
        "categoryId": "183973",
        "categoryName": "Pumps",
        "categoryTreeNodeLevel": 3,
        "path": ["Business & Industrial", "Hydraulics, Pneumatics, Pumps & Plumbing", "Pumps"],
    },
    "guitar": {
        "categoryId": "3858",
        "categoryName": "Guitars & Basses",
        "categoryTreeNodeLevel": 2,
        "path": ["Musical Instruments & Gear", "Guitars & Basses"],
    },
    "tractor": {
        "categoryId": "177651",
        "categoryName": "Attachments",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "Heavy Equipment, Parts & Attachments", "Attachments"],
    },
    "attachment": {
        "categoryId": "177651",
        "categoryName": "Attachments",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "Heavy Equipment, Parts & Attachments", "Attachments"],
    },
    "coin": {
        "categoryId": "173629",
        "categoryName": "Coin Silver (.900)",
        "categoryTreeNodeLevel": 4,
        "path": ["Coins & Paper Money", "Bullion", "Silver", "Coin Silver (.900)"],
    },
    "autoclave": {
        "categoryId": "185153",
        "categoryName": "Sterilizers & Autoclaves",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "Healthcare, Lab & Dental", "Medical & Lab Equipment", "Sterilizers & Autoclaves"],
    },
    "lathe": {
        "categoryId": "9723",
        "categoryName": "Lathes",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "CNC, Metalworking & Manufacturing", "Metalworking Equipment", "Lathes"],
    },
    "oscilloscope": {
        "categoryId": "104247",
        "categoryName": "Oscilloscopes & Vectorscopes",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "Test, Measurement & Inspection", "Analyzers & Data Acquisition", "Oscilloscopes & Vectorscopes"],
    },
    "dental chair": {
        "categoryId": "83643",
        "categoryName": "Dental Chairs",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "Healthcare, Lab & Dental", "Dental Equipment", "Dental Chairs"],
    },
    "sewing machine": {
        "categoryId": "608",
        "categoryName": "Sewing Machines",
        "categoryTreeNodeLevel": 3,
        "path": ["Crafts", "Sewing", "Sewing Machines"],
    },
    "welder": {
        "categoryId": "171584",
        "categoryName": "Welders",
        "categoryTreeNodeLevel": 4,
        "path": ["Business & Industrial", "CNC, Metalworking & Manufacturing", "Welding & Soldering Equipment", "Welders"],
    },
    "telescope": {
        "categoryId": "74927",
        "categoryName": "Telescopes",
        "categoryTreeNodeLevel": 3,
        "path": ["Cameras & Photo", "Telescopes & Binoculars", "Telescopes"],
    },
    "flooring": {
        "categoryId": "20593",
        "categoryName": "Flooring & Tiles",
        "categoryTreeNodeLevel": 3,
        "path": ["Home & Garden", "Building & Hardware", "Flooring & Tiles"],
    },
    "brake": {
        "categoryId": "33559",
        "categoryName": "Brakes & Brake Parts",
        "categoryTreeNodeLevel": 3,
        "path": ["eBay Motors", "Parts & Accessories", "Car & Truck Parts", "Brakes & Brake Parts"],
    },
    "ring": {
        "categoryId": "92892",
        "categoryName": "Engagement Rings",
        "categoryTreeNodeLevel": 3,
        "path": ["Jewelry & Watches", "Engagement & Wedding", "Engagement Rings"],
    },
    "table": {
        "categoryId": "38202",
        "categoryName": "Tables",
        "categoryTreeNodeLevel": 3,
        "path": ["Home & Garden", "Furniture", "Tables"],
    },
    "bike": {
        "categoryId": "177831",
        "categoryName": "Bicycles",
        "categoryTreeNodeLevel": 3,
        "path": ["Sporting Goods", "Cycling", "Bicycles"],
    },
    "thermometer": {
        "categoryId": "20668",
        "categoryName": "Cooking Thermometers",
        "categoryTreeNodeLevel": 4,
        "path": ["Home & Garden", "Kitchen, Dining & Bar", "Kitchen Tools & Gadgets", "Thermometers"],
    },
    # Common core consumer electronics / lifestyle categories
    "laptop": {
        "categoryId": "177",
        "categoryName": "PC Laptops & Netbooks",
        "categoryTreeNodeLevel": 3,
        "path": ["Computers/Tablets & Networking", "Laptops & Netbooks", "PC Laptops & Netbooks"],
    },
    "notebook": {
        "categoryId": "177",
        "categoryName": "PC Laptops & Netbooks",
        "categoryTreeNodeLevel": 3,
        "path": ["Computers/Tablets & Networking", "Laptops & Netbooks", "PC Laptops & Netbooks"],
    },
    "thinkpad": {
        "categoryId": "177",
        "categoryName": "PC Laptops & Netbooks",
        "categoryTreeNodeLevel": 3,
        "path": ["Computers/Tablets & Networking", "Laptops & Netbooks", "PC Laptops & Netbooks"],
    },
    "t14": {
        "categoryId": "177",
        "categoryName": "PC Laptops & Netbooks",
        "categoryTreeNodeLevel": 3,
        "path": ["Computers/Tablets & Networking", "Laptops & Netbooks", "PC Laptops & Netbooks"],
    },
    "phone": {
        "categoryId": "9355",
        "categoryName": "Cell Phones & Smartphones",
        "categoryTreeNodeLevel": 2,
        "path": ["Cell Phones & Accessories", "Cell Phones & Smartphones"],
    },
    "desk": {
        "categoryId": "261262",
        "categoryName": "Desks & Secretaries",
        "categoryTreeNodeLevel": 3,
        "path": ["Home & Garden", "Furniture", "Desks & Secretaries"],
    },
    "shoes": {
        "categoryId": "15709",
        "categoryName": "Athletic Shoes",
        "categoryTreeNodeLevel": 3,
        "path": ["Clothing, Shoes & Accessories", "Men's Shoes", "Athletic Shoes"],
    },
    "credenza": {
        "categoryId": "183322",
        "categoryName": "Sideboards & Buffets",
        "categoryTreeNodeLevel": 3,
        "path": ["Home & Garden", "Furniture", "Sideboards & Buffets"],
    },
    "college bag": {
        "categoryId": "260988",
        "categoryName": "Backpacks & Bags",
        "categoryTreeNodeLevel": 3,
        "path": ["Clothing, Shoes & Accessories", "Men's Bags", "Backpacks & Bags"],
    },
    "bag": {
        "categoryId": "260988",
        "categoryName": "Backpacks & Bags",
        "categoryTreeNodeLevel": 3,
        "path": ["Clothing, Shoes & Accessories", "Men's Bags", "Backpacks & Bags"],
    },
    "backpack": {
        "categoryId": "260988",
        "categoryName": "Backpacks & Bags",
        "categoryTreeNodeLevel": 3,
        "path": ["Clothing, Shoes & Accessories", "Men's Bags", "Backpacks & Bags"],
    },
}

OFFLINE_TAXONOMY_ASPECTS: Dict[str, List[Dict[str, Any]]] = {
    "177": [
        {"name": "RAM Size", "localizedAspectName": "RAM Size", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "SSD Capacity", "localizedAspectName": "SSD Capacity", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Screen Size", "localizedAspectName": "Screen Size", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Processor", "localizedAspectName": "Processor", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Brand", "localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Model", "localizedAspectName": "Model", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
    ],
    "15709": [
        {
            "name": "Brand",
            "localizedAspectName": "Brand",
            "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"},
            "aspectValues": [
                {"localizedValue": "adidas"},
                {"localizedValue": "Nike"},
                {"localizedValue": "New Balance"},
                {"localizedValue": "ASICS"},
                {"localizedValue": "Puma"},
            ],
        },
        {"name": "US Shoe Size", "localizedAspectName": "US Shoe Size", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Color", "localizedAspectName": "Color", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Department", "localizedAspectName": "Department", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
    ],
    "9355": [
        {"name": "Storage Capacity", "localizedAspectName": "Storage Capacity", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
        {"name": "Color", "localizedAspectName": "Color", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
        {"name": "Network", "localizedAspectName": "Network", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
        {"name": "Brand", "localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
        {"name": "Model", "localizedAspectName": "Model", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
    ],
    "26232": [
        {"name": "Rotor Type", "localizedAspectName": "Rotor Type", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Speed Type", "localizedAspectName": "Speed Type", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Brand", "localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
    ],
    "26233": [
        {"name": "Rotor Type", "localizedAspectName": "Rotor Type", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Speed Type", "localizedAspectName": "Speed Type", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Brand", "localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
    ],
    "88057": [
        {"name": "Item Width", "localizedAspectName": "Item Width", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Item Height", "localizedAspectName": "Item Height", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Material", "localizedAspectName": "Material", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Brand", "localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
    ],
    "261262": [
        {"name": "Item Width", "localizedAspectName": "Item Width", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
        {"name": "Item Height", "localizedAspectName": "Item Height", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
        {"name": "Material", "localizedAspectName": "Material", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
        {"name": "Brand", "localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
    ],
    "260988": [
        {"name": "Laptop Compartment", "localizedAspectName": "Laptop Compartment", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Material", "localizedAspectName": "Material", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Features", "localizedAspectName": "Features", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Capacity", "localizedAspectName": "Capacity", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Color", "localizedAspectName": "Color", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1, "aspectUsage": "RECOMMENDED"}},
        {"name": "Brand", "localizedAspectName": "Brand", "aspectConstraint": {"aspectDataType": "STRING", "maxValues": 1}},
    ],
}


