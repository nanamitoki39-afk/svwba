"""Scrollable message bubbles. Assistant left, user right; all updates stay in Tk."""
import tkinter as tk
import tkinter.font as tkfont

PANEL='#171c25'


def wrapped_lines(text,font,width):
    count=0
    for line in text.split('\n'):
        if not line:count+=1;continue
        while line:
            lo,hi=1,len(line)
            while lo<hi:
                mid=(lo+hi+1)//2
                if font.measure(line[:mid])<=width:lo=mid
                else:hi=mid-1
            line=line[lo:];count+=1
    return max(1,count)


class MessageBubble:
    def __init__(self,view,role,text):
        self.view,self.role,self.text=view,role,text
        self.error=False
        self.viewport=0
        self.row=tk.Frame(view.inner,bg=PANEL)
        self.row.pack(fill='x',pady=(7,5))
        self.canvas=tk.Canvas(self.row,bg=PANEL,highlightthickness=0,bd=0,height=1)
        self.canvas._art_chat_canvas=True
        self.canvas.pack(side='right' if role=='user' else 'left',padx=10)
        self.font=view.message_font
        self.name_font=view.name_font
        self.label=tk.Text(self.canvas,width=1,height=1,wrap='char',font=self.font,
            fg='#efe9dc',relief='flat',bd=0,highlightthickness=0,padx=0,pady=0,
            selectbackground='#645943',selectforeground='#ffffff',state='disabled',cursor='xterm',takefocus=False)
        self.window_id=self.canvas.create_window(0,0,window=self.label,anchor='nw')
        if view.colors:
            from ui_theme import paint_console
            paint_console(self.row,view.colors)
        self.canvas.bind('<MouseWheel>',view._wheel)
        self.label.bind('<MouseWheel>',view._wheel)
        self.set_text(text)

    def set_text(self,text,error=False):
        self.text,self.error=str(text),bool(error)
        self.display_text=self.text.expandtabs(4)
        self.label.configure(state='normal');self.label.delete('1.0','end')
        self.label.insert('1.0',self.display_text);self.label.configure(state='disabled')
        self.layout(self.viewport or max(240,self.view.canvas.winfo_width()),force=True)

    def layout(self,viewport,force=False):
        if viewport==self.viewport and not force:return
        self.viewport=viewport
        scale=max(.8,self.font.metrics('linespace')/20)
        pad=max(10,round(10*scale));tail=6
        maximum=max(60,min(round(viewport*.77),viewport-30))
        natural=max([self.font.measure(line) for line in self.display_text.split('\n')]+[0])
        width=min(maximum,max(round(85*scale),natural+2*pad+tail))
        inner=max(20,width-2*pad-tail)
        lines=wrapped_lines(self.display_text,self.font,inner)
        name_height=self.name_font.metrics('linespace')
        text_height=lines*self.font.metrics('linespace')+4
        height=pad*2+name_height+6+text_height
        fill='#353027' if self.role=='user' else '#222c36'
        edge='#766347' if self.role=='user' else '#435b64'
        if self.error:edge='#a56f60'
        from ui_theme import themed_config
        colors=self.view.colors
        themed_config(self.label,colors,bg=fill,fg='#e7afa0' if self.error else '#efe9dc')
        fill,edge=colors.get(fill,fill),colors.get(edge,edge)
        self.canvas.configure(width=width,height=height)
        self.canvas.delete('shape');self.canvas.delete('name')
        x=0 if self.role=='user' else tail
        right=width-tail if self.role=='user' else width
        r=min(12,round(8*scale))
        points=[x+r,1,right-r,1,right-1,1,right-1,r,
                right-1,height-r,right-1,height-1,right-r,height-1,
                x+r,height-1,x+1,height-1,x+1,height-r,x+1,r,x+1,1]
        self.canvas.create_polygon(points,smooth=True,splinesteps=20,
                                   fill=fill,outline=edge,tags='shape')
        if self.role=='user':points=[right-1,18,right+tail-1,23,right-1,28]
        else:points=[x+1,18,1,23,x+1,28]
        self.canvas.create_polygon(points,fill=fill,outline='',tags='shape')
        self.canvas.create_text(x+pad,pad,text='你' if self.role=='user' else '鲸鲸',
            anchor='nw',font=self.name_font,fill=colors.get('#e6c995','#e6c995') if self.role=='user' else colors.get('#9bc3c0','#9bc3c0'),tags='name')
        self.canvas.coords(self.window_id,x+pad,pad+name_height+6)
        self.canvas.itemconfigure(self.window_id,width=inner,height=text_height)
        self.canvas.tag_raise(self.window_id)


class BubbleView(tk.Frame):
    def __init__(self,parent):
        super().__init__(parent,bg=PANEL,highlightthickness=1,highlightbackground='#3e424a')
        self.message_font=tkfont.Font(root=self,family='Microsoft YaHei UI',size=10)
        self.name_font=tkfont.Font(root=self,family='Microsoft YaHei UI',size=9,weight='bold')
        self._layout_width=None
        self.colors={}
        self.items=[];self.follow_bottom=True;self._job=None;self.closed=False
        self.on_load_older=None;self._loading_older=False;self._anchor=None;self._anchor_job=None
        self.columnconfigure(0,weight=1);self.rowconfigure(0,weight=1)
        self.canvas=tk.Canvas(self,bg=PANEL,bd=0,highlightthickness=0,width=1,height=100)
        self.canvas._art_chat_canvas=True
        self.canvas.grid(row=0,column=0,sticky='nsew')
        self.scroll=tk.Canvas(self,bg=PANEL,bd=0,highlightthickness=0,width=7,height=1)
        self.scroll.grid(row=0,column=1,sticky='ns')
        self.inner=tk.Frame(self.canvas,bg=PANEL)
        self.inner_id=self.canvas.create_window(0,0,window=self.inner,anchor='nw')
        self.canvas.configure(yscrollcommand=self._thumb)
        self.canvas.bind('<Configure>',lambda e:self._schedule())
        self.inner.bind('<Configure>',lambda e:self._schedule())
        self.scroll.bind('<Configure>',lambda e:self._thumb(*self.canvas.yview()))
        self.scroll.bind('<Button-1>',self._scroll_to);self.scroll.bind('<B1-Motion>',self._scroll_to)
        self.canvas.bind('<MouseWheel>',self._wheel);self.inner.bind('<MouseWheel>',self._wheel)
        self.latest_button=tk.Button(self,text='↓',command=self.go_latest,bg='#423a2c',fg='#f1d9a7',
            activebackground='#5d4c32',activeforeground='#fff0ca',relief='flat',bd=0,
            font=('Segoe UI',14,'bold'),padx=9,pady=2,cursor='hand2',takefocus=True)
        self.bind('<Destroy>',self._destroyed,add='+')

    def _apply_bubble_palette(self,colors):
        if self.colors!=colors:
            self.colors=dict(colors)
            self.scroll.itemconfigure('thumb',fill=colors.get('#9e7d49','#78674c'))
            for item in self.items:
                item.layout(item.viewport or max(240,self.canvas.winfo_width()),force=True)

    def add_message(self,role,text,record_id=None):
        item=MessageBubble(self,role,text);item.record_id=record_id;self.items.append(item)
        self.follow_bottom=True;self._anchor=None;self._schedule();return item

    def prepend(self,records):
        if not records:return
        if self._anchor is None:
            top=self.canvas.canvasy(0)
            visible=next((item for item in self.items if item.row.winfo_y()+item.row.winfo_height()>top),self.items[0] if self.items else None)
            if visible:self._anchor={'item':visible,'offset':visible.row.winfo_y()-top,'last':None}
        self.follow_bottom=False
        for record in reversed(records):
            item=MessageBubble(self,record['role'],record['content'])
            item.record_id=record['id']
            if record.get('state')=='error':item.set_text(item.text,error=True)
            if self.items:item.row.pack_configure(before=self.items[0].row)
            self.items.insert(0,item)
        self._schedule()
        if self._anchor_job is None:self._anchor_job=self.after(15,self._restore_anchor)

    def _restore_anchor(self):
        self._anchor_job=None
        if self.closed:return
        box=self.canvas.bbox(self.inner_id) or (0,0,0,0)
        height=box[3]-box[1]
        anchor=self._anchor
        if anchor and height and anchor['item'] in self.items:
            target=max(0,anchor['item'].row.winfo_y()-anchor['offset'])
            self.canvas.yview_moveto(target/height)
            signature=(target,height)
            if signature!=anchor['last'] or self._job is not None:
                anchor['last']=signature
                self._anchor_job=self.after(15,self._restore_anchor)
                return
        self._anchor=None;self._loading_older=False

    def _older(self):
        if not self._loading_older and self.on_load_older and self.canvas.yview()[0]<=.025:
            self._loading_older=True
            try:
                if not self.on_load_older():self._loading_older=False
            except Exception:
                self._loading_older=False;raise

    def go_latest(self):
        self.follow_bottom=True;self._anchor=None
        self.canvas.yview_moveto(1);self.latest_button.place_forget()

    def update_message(self,item,text,error=False):
        if item not in self.items:return
        item.set_text(text,error=error);self._schedule()

    def _schedule(self):
        if not self.closed and self._job is None:self._job=self.after_idle(self._layout)

    def _layout(self):
        self._job=None
        if self.closed:return
        width=max(1,self.canvas.winfo_width())
        if width != self._layout_width:
            self._layout_width=width
            self.canvas.itemconfigure(self.inner_id,width=width)
            for item in self.items:item.layout(width)
        self.canvas.configure(scrollregion=self.canvas.bbox(self.inner_id))
        if self.follow_bottom:self.canvas.yview_moveto(1)

    def _thumb(self,first,last):
        self.scroll.delete('thumb')
        if float(last)-float(first)<.999:
            h=max(1,self.scroll.winfo_height())
            self.scroll.create_rectangle(1,h*float(first),5,max(h*float(last),h*float(first)+8),
                                         fill=self.colors.get('#9e7d49','#78674c'),outline='',tags='thumb')
        distance=self._distance_from_latest(last)
        if self.items and distance>max(120,self.canvas.winfo_height()*.4):
            size=max(28,round(self.canvas.winfo_fpixels('1i')/96*30))
            self.latest_button.place(relx=1,rely=1,x=-18,y=-12,anchor='se',width=size,height=size)
            self.latest_button.lift()
        else:self.latest_button.place_forget()

    def _distance_from_latest(self,last=None):
        region=self.canvas.tk.splitlist(self.canvas.cget('scrollregion'))
        if not region:
            return 0
        if last is None:
            last=self.canvas.yview()[1]
        return (1-float(last))*max(0,float(region[3])-float(region[1]))

    def _wheel(self,event):
        delta=event.delta
        if delta:self.canvas.yview_scroll(-max(1,abs(delta)//120)*(1 if delta>0 else -1)*3,'units')
        self.follow_bottom=self._distance_from_latest()<=12
        if delta>0:self._older()
        return 'break'

    def _scroll_to(self,event):
        self.canvas.yview_moveto(max(0,min(1,event.y/max(1,self.scroll.winfo_height()))))
        self.follow_bottom=self._distance_from_latest()<=12
        self._older()

    def get(self,*args):
        return '\n\n'.join(('你' if item.role=='user' else '鲸鲸')+'\n'+item.text for item in self.items)

    def clear(self):
        for item in self.items:item.row.destroy()
        self.items=[];self.follow_bottom=True;self._anchor=None;self.latest_button.place_forget();self._schedule()

    def _destroyed(self,event):
        if event.widget is self:
            self.closed=True
            self.on_load_older=None
            self.items.clear()  # Release Tk fonts/widgets on their owning thread.
            if self._anchor_job is not None:
                try:self.after_cancel(self._anchor_job)
                except tk.TclError:pass
            if self._job is not None:
                try:self.after_cancel(self._job)
                except tk.TclError:pass
