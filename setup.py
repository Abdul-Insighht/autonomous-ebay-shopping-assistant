from setuptools import find_namespace_packages, setup

setup(
    name="artemis",
    version="1.0.0",
    description="Autonomous eBay Shopping Assistant",
    packages=find_namespace_packages(include=["artemis*", "backend*", "config"]),
    package_data={"config": ["categories.json", "ebay-filter-capability.schema.json", "ebay_filter_registry.sql"]},
    extras_require={"postgres": ["psycopg[binary]>=3.2,<4"]},
    install_requires=[
        "fastapi>=0.115.0",
        "uvicorn>=0.30.0",
        "httpx>=0.27.0",
        "pydantic>=2.8.0",
        "python-dotenv>=1.0.0",
        "jsonschema>=4.23.0",
        "pillow>=10.4.0",
        "websockets>=13.0",
    ],
)
