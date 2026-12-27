import os, pymysql
from dotenv import load_dotenv
from pymysql.cursors import DictCursor
from dbutils.pooled_db import PooledDB

load_dotenv()


pool = PooledDB(
    creator=pymysql, maxconnections=10,
    host=os.getenv("DB_HOST"),
    user=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    database=os.getenv("DB_NAME"),
    cursorclass=DictCursor,
    autocommit=False,

)

def get_db():
    return pool.connection()