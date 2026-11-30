"""Local chat history. SQLite transactions keep replies atomic and allow paging."""
from pathlib import Path
import sqlite3
import time

DEFAULT_PATH=Path(__file__).resolve().parent/'logs/companion-chat.sqlite3'


class History:
    def __init__(self,path=DEFAULT_PATH):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(str(self.path),timeout=1)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY,role TEXT NOT NULL,content TEXT NOT NULL,
            state TEXT NOT NULL,created_at REAL NOT NULL)''')
        with self.db:
            self.db.execute("UPDATE messages SET state='interrupted',content=CASE WHEN content='' THEN '上次回复未完成' ELSE content||char(10)||char(10)||'[上次回复未完成]' END WHERE state='pending'")

    def page(self,before=None,limit=30):
        sql='SELECT id,role,content,state,created_at FROM messages'
        params=[]
        if before is not None:sql+=' WHERE id<?';params.append(int(before))
        sql+=' ORDER BY id DESC LIMIT ?';params.append(int(limit))
        names=['id','role','content','state','created_at']
        return [dict(zip(names,row)) for row in reversed(self.db.execute(sql,params).fetchall())]

    def begin(self,text):
        with self.db:
            user=self.db.execute('INSERT INTO messages(role,content,state,created_at) VALUES(?,?,?,?)',('user',text,'done',time.time())).lastrowid
            reply=self.db.execute('INSERT INTO messages(role,content,state,created_at) VALUES(?,?,?,?)',('assistant','','pending',time.time())).lastrowid
        return user,reply

    def update(self,identifier,text,state):
        with self.db:self.db.execute('UPDATE messages SET content=?,state=? WHERE id=?',(text,state,int(identifier)))

    def context(self):
        result=[];pending=None
        for row in self.page(limit=200):
            if row['role']=='user':pending=row['content']
            else:
                if row['state']=='done' and pending is not None:
                    result.extend([{'role':'user','content':pending},{'role':'assistant','content':row['content']}])
                pending=None
        return result[-24:]

    def clear(self):
        with self.db:self.db.execute('DELETE FROM messages')

    def close(self):self.db.close()
