"""Manual companion chat. Workers communicate through a queue, never Tk calls."""
import queue
import threading
import time
import tkinter as tk

BG, PANEL, GOLD, FG, DIM = '#12161d','#171c25','#d9bf85','#efe9dc','#a9b4bf'
THINKING_TEXT = 'AI 思考中…'


def _ime_composing(widget):
    try:
        import ctypes as c
        from ctypes import wintypes as w
        api=c.WinDLL('imm32')
        api.ImmGetContext.argtypes=(w.HWND,);api.ImmGetContext.restype=w.HANDLE
        api.ImmGetCompositionStringW.argtypes=(w.HANDLE,w.DWORD,c.c_void_p,w.DWORD)
        api.ImmGetCompositionStringW.restype=w.LONG
        api.ImmReleaseContext.argtypes=(w.HWND,w.HANDLE)
        hwnd=w.HWND(widget.winfo_id());context=api.ImmGetContext(hwnd)
        if not context:return False
        try:return api.ImmGetCompositionStringW(context,8,None,0)>0
        finally:api.ImmReleaseContext(hwnd,context)
    except (AttributeError,OSError):return False


class ChatWindow:
    def __init__(self,master,client_factory=None,history_path=None):
        if client_factory is None:
            from companion import Companion
            client_factory=Companion
        self.client_factory=client_factory
        self.client=None
        self.closed=False
        self.busy=False
        self.request_id=0
        self.messages=[]
        self.events=queue.Queue()
        self.poll_id=None
        self.store=None;self.history_error='';self.pending_reply_id=None
        self._oldest_loaded=None;self._has_older=False;self._last_checkpoint=0
        try:
            from chat_history import History,DEFAULT_PATH
            self.store=History(history_path if history_path is not None else DEFAULT_PATH)
        except Exception as exc:self.history_error=str(exc)
        self.window=tk.Toplevel(master)
        self.window.withdraw()
        self.window.title('影之诗 · AI 陪玩聊天')
        self.window.configure(bg=BG)
        self.window.attributes('-topmost',True)
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.window.bind('<Destroy>',self._destroyed,add='+')
        import ui_dpi
        scale=ui_dpi.SCALE
        width=min(round(530*scale),master.winfo_screenwidth()-48)
        height=min(round(540*scale),master.winfo_screenheight()-80)
        self.window.geometry('%dx%d'%(max(320,width),max(320,height)))
        self.window.minsize(min(width,420),min(height,360))
        body=tk.Frame(self.window,bg=BG,padx=16,pady=14);body.pack(fill='both',expand=True)
        head=tk.Frame(body,bg=BG);head.grid(row=0,column=0,sticky='ew')
        body.columnconfigure(0,weight=1);body.rowconfigure(2,weight=1)
        tk.Label(head,text='和鲸鲸聊一聊',bg=BG,fg=GOLD,
                 font=('Microsoft YaHei UI',12,'bold')).pack(side='left')
        tk.Button(head,text='清空对话',command=self.confirm_clear,bg=PANEL,fg=DIM,
                  font=('Microsoft YaHei UI',9),relief='flat',bd=0,padx=10,pady=5).pack(side='right')
        from ui_theme import divider,polish
        divider(body).grid(row=1,column=0,sticky='ew',pady=(10,8))
        from chat_bubbles import BubbleView
        self.transcript=BubbleView(body)
        self.transcript.grid(row=2,column=0,sticky='nsew')
        self.reply_bubble=None
        tk.Label(body,text='Enter 发送 · Shift+Enter 换行 · 输入「检查场面」获取对局建议',bg=BG,fg=DIM,
                 font=('Microsoft YaHei UI',9),anchor='w').grid(row=3,column=0,sticky='ew',pady=(10,5))
        self.input=tk.Text(body,width=1,height=3,wrap='word',bg='#1b222c',fg=FG,insertbackground=GOLD,
            selectbackground='#645943',selectforeground='#ffffff',
            font=('Microsoft YaHei UI',10),bd=0,highlightthickness=1,
            highlightbackground='#555044',highlightcolor=GOLD,padx=10,pady=8)
        self.input.grid(row=4,column=0,sticky='ew');self.input.bind('<Return>',self._return)
        footer=tk.Frame(body,bg=BG);footer.grid(row=5,column=0,sticky='ew',pady=(10,0))
        self.status=tk.StringVar(self.window,value='可以开始聊天')
        tk.Label(footer,textvariable=self.status,bg=BG,fg=DIM,font=('Microsoft YaHei UI',9)).pack(side='left')
        self.send_button=tk.Button(footer,text='发送',command=self._button,bg='#3e382b',fg='#f1ddb1',
            activebackground='#5a4b32',relief='flat',bd=0,padx=22,pady=6,font=('Microsoft YaHei UI',10))
        self.send_button.pack(side='right');polish(body)
        try:
            import ui_icon
            icon=ui_icon.icon_path('icon.ico')
            if icon:self.window.iconbitmap(icon)
        except Exception:pass
        self.poll_id=self.window.after(40,self._pump)
        self.transcript.on_load_older=self._load_older
        self._load_history()
        from ui_theme import watch_console_theme
        watch_console_theme(self.window)
        from page_artwork import show_dialog
        def show():
            show_dialog(self.window)
            if self.window.winfo_exists():
                self.input.focus_set()
        self.window.after_idle(show)

    def _load_history(self):
        if self.store is None:
            self.status.set('本地记录不可用：'+self.history_error[:80]);return
        try:
            records=self.store.page(limit=30)
            for record in records:
                item=self.transcript.add_message(record['role'],record['content'],record_id=record['id'])
                if record['state']=='error':self.transcript.update_message(item,item.text,error=True)
            self._oldest_loaded=records[0]['id'] if records else None
            self._has_older=len(records)==30
            self.messages=self.store.context()
        except Exception as exc:self.status.set('历史记录读取失败：'+str(exc)[:80])

    def _load_older(self):
        if not self._has_older or self.store is None:return False
        try:
            records=self.store.page(before=self._oldest_loaded,limit=30)
            if records:
                self._oldest_loaded=records[0]['id'];self.transcript.prepend(records)
            self._has_older=len(records)==30
            return bool(records)
        except Exception as exc:
            self.status.set('历史记录读取失败：'+str(exc)[:80]);return False

    def _save_reply(self,text,state):
        if self.store is not None and self.pending_reply_id is not None:
            try:self.store.update(self.pending_reply_id,text,state);return True
            except Exception as exc:
                if not self.closed:self.status.set('消息保存失败：'+str(exc)[:80])
        return False

    def confirm_clear(self):
        from tkinter import messagebox
        if messagebox.askyesno('清空聊天记录','这会删除本地保存的全部对话，确定继续吗？',parent=self.window):self.clear()

    def _return(self,event):
        if event.state&1 or _ime_composing(self.input):return None
        if not self.busy:self.send()
        return 'break'

    def _button(self):
        self.cancel() if self.busy else self.send()

    def _reply(self,text,tag=None):
        self.transcript.update_message(self.reply_bubble,text,error=tag=='error')

    def send(self):
        if self.closed or self.busy:return
        text=self.input.get('1.0','end-1c').strip()
        if not text:return
        if len(text)>4000:
            self.status.set('一条消息最多 4000 字');return
        if self.client is None:self.client=self.client_factory()
        client=self.client
        if self.store is None:
            self.status.set('本地记录不可用，请检查助手目录权限');return
        try:user_id,self.pending_reply_id=self.store.begin(text)
        except Exception as exc:
            self.status.set('消息未保存：'+str(exc)[:80]);return
        self._last_checkpoint=time.monotonic()
        self._history_base=len(self.messages)
        self.messages.append({'role':'user','content':text})
        history=[dict(item) for item in self.messages]
        self.input.delete('1.0','end')
        self.transcript.add_message('user',text,record_id=user_id)
        self.reply_bubble=self.transcript.add_message('assistant',THINKING_TEXT,record_id=self.pending_reply_id)
        self.busy=True;self.request_id+=1;request_id=self.request_id
        self.status.set(THINKING_TEXT);self.send_button.configure(text='停止')
        events=self.events
        def work():
            sent=[0.0]
            def chunk(value):
                now=time.monotonic()
                if now-sent[0]>=.04:
                    events.put((request_id,'chunk',value));sent[0]=now
            try:
                result=client.chat_reply(history,on_chunk=chunk)
                if result:events.put((request_id,'done',result))
                else:events.put((request_id,'error',getattr(client,'last_error','') or '没有收到回复，请稍后重试。'))
            except Exception as exc:events.put((request_id,'error','聊天请求失败：'+str(exc)[:240]))
        try:threading.Thread(target=work,daemon=True,name='companion-manual-chat').start()
        except RuntimeError as exc:
            self.events.put((request_id,'error','无法启动聊天请求：'+str(exc)))

    def _pump(self):
        if self.closed:return
        while not self.events.empty():
            request_id,kind,text=self.events.get_nowait()
            if request_id!=self.request_id or not self.busy:continue
            if kind=='chunk':
                self._reply(text)
                if time.monotonic()-self._last_checkpoint>=1:
                    self._save_reply(text,'pending');self._last_checkpoint=time.monotonic()
            else:
                self._reply(text,'error' if kind=='error' else None)
                saved=self._save_reply(text,'done' if kind=='done' else 'error')
                if kind=='done':
                    from pet_models import send_reply_cue
                    send_reply_cue(text)
                    self.messages.append({'role':'assistant','content':text})
                    self.messages=self.messages[-24:]
                else:self.messages=self.messages[:self._history_base]
                self.busy=False;self.send_button.configure(text='发送')
                if saved:self.status.set('回复完成' if kind=='done' else '发送失败，可重试')
        self.poll_id=self.window.after(40,self._pump)

    def cancel(self):
        if not self.busy:return
        self.request_id+=1;self.busy=False
        self.messages=self.messages[:self._history_base]
        if self.client is not None:self.client.close();self.client=None
        previous=self.reply_bubble.text if self.reply_bubble is not None else ''
        self._reply((previous+'\n\n[已停止]') if previous and previous!=THINKING_TEXT else '已停止生成')
        saved=self._save_reply(self.reply_bubble.text,'stopped')
        self.send_button.configure(text='发送')
        if saved:self.status.set('已停止生成')

    def clear(self):
        self.cancel()
        if self.store is not None:
            try:self.store.clear()
            except Exception as exc:
                self.status.set('无法清空本地记录：'+str(exc)[:80]);return
        self.messages=[];self._oldest_loaded=None;self._has_older=False
        self.transcript.clear();self.reply_bubble=None;self.status.set('对话已清空')

    def _destroyed(self,event):
        if event.widget is self.window:
            self.close(destroy_window=False)

    def close(self,destroy_window=True):
        if self.closed:return
        self.closed=True
        if self.busy and self.reply_bubble is not None:
            partial=self.reply_bubble.text
            self._save_reply('回复未完成' if partial in (THINKING_TEXT,'正在回复…') else partial,'stopped')
        self.request_id+=1;self.busy=False
        if self.store is not None:self.store.close();self.store=None
        if self.poll_id is not None:
            try:self.window.after_cancel(self.poll_id)
            except tk.TclError:pass
        if self.client is not None:self.client.close();self.client=None
        self.reply_bubble=None
        if destroy_window:
            self.transcript.clear()
            self.window.destroy()
