#!/usr/bin/env python
import time

import psycopg2
from psycopg import cursor
from psycopg2.extras import execute_values
import threading
set_timezone:str="set timezone to 'america/new_york';"
dbparams = {"dbname": "root", "user": "root", "password": "", "host": "localhost", "port": "5432"}



class database(threading.Thread):
    set_timezone: str = "set timezone to 'america/new_york';"
    def __init__(self, _dbparams: dict = dbparams):
        super().__init__()
        self._dbparams = _dbparams
        try:
            self.conn = psycopg2.connect(**self._dbparams)
            self.is_connected = (self.conn is not None)
        except Exception as e:
            raise e
        self.execute_statement(set_timezone)
        self.start()

    def run(self):
        while self.is_connected:
            time.sleep(.8)
        self.closedb()

    def execute_statement(self,query:str):
        if self.is_connected:
            def __execute_async():
                    cur = self.conn.cursor()
                    try:
                        cur.execute(query=query)
                        self.commit()
                        print("committed",time.time())
                    except Exception as e : print(str(e))
                    finally:  cur.close()
            threading.Thread(target=__execute_async).start()
        else: raise Exception("database not connected")



    def execute_returning_list(self,query:str, args:list=[]):
        if self.is_connected:
            cur = self.conn.cursor()
            cur.execute(query=query, vars=args)
            results = cur.fetchall()
            self.commit()
            cur.close()
            return results
        else: raise Exception("database not connected")

    def execute_returning_single(self,query:str, args:tuple=[]):
        if self.is_connected:
            cur = self.conn.cursor()
            cur.execute(query=query, vars=args)
            result = cur.fetchall()[-1]
            self.commit()
            cur.close()
            return result
        else: raise Exception("database not connected")

    def execute_function(self,function:str, args:list=[]):
        if self.is_connected:
            cur = self.conn.cursor()
            cur.callproc(function, args)
            self.commit()
            cur.close()
        else: raise Exception("database not connected")

    def commit(self):
        if self.is_connected:
            try: self.conn.commit()
            except Exception as e : print(str(e))
        else: raise Exception("database not connected")
        
    def rollback(self):
        if self.is_connected:
            try: self.conn.rollback()
            except Exception as e : print(str(e))
        else: raise Exception("database not connected")
        
    def closedb(self):
        if self.is_connected:
            self.is_connected = False
            self.conn.close()
            threading.Thread(target=self.join).start()
        else: raise Exception("database not connected")



