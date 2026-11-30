"""test whole stack: driver (Airflow) -> master/worker -> catalog -> Silo."""
import sys
from pyspark.sql import SparkSession

spark = SparkSession.builder.appName("smoke_test").getOrCreate()

# python driver version = exe python version
driver_py = sys.version.split()[0]
executor_py = spark.sparkContext.parallelize([0], 1).map(lambda _: __import__("sys").version.split()[0]).first()
print(f"driver python={driver_py}  executor python={executor_py}")

#create namespace, table, write files, show
spark.sql("CREATE NAMESPACE IF NOT EXISTS silver")
spark.sql("CREATE TABLE IF NOT EXISTS silver.smoke (id INT, name STRING) USING iceberg")
spark.sql("INSERT INTO silver.smoke VALUES (1, 'a'), (2, 'b')")
spark.sql("SELECT * FROM silver.smoke").show()
#free cores
spark.stop()