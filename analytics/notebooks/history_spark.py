# Databricks notebook source
# Optional portable notebook; the same transformations run in local PySpark.
# This is not a deployed Databricks workspace or a requirement to create one.
# COMMAND ----------
from analytics.spark_history import frames
from pyspark.sql import SparkSession

# COMMAND ----------
# Edit to an existing lake location you control. For a Databricks environment,
# paths must be readable by its Spark runtime. Never upload raw API responses.
lake_uri = ""  # e.g. an authorized volume containing only Parquet partitions
if not lake_uri:
    raise ValueError("Set lake_uri first, or use python -m analytics.spark_history locally")

# COMMAND ----------
spark = SparkSession.getActiveSession() or SparkSession.builder.getOrCreate()
outputs = frames(spark, [lake_uri.rstrip("/") + "/snapshot_date=*/capacity.parquet"], lake_uri)
for name, df in outputs.items():
    print(name)
    df.show(10, truncate=False)
