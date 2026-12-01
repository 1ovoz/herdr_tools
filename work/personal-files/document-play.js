// Keep one ordered command stream per document. A resize or wheel burst only
// needs its final geometry/distance, while each click and keystroke is distinct.
export class DocumentPlay {
  constructor(request,onFrame) { this.request=request; this.onFrame=onFrame; this.queue=[]; this.generation=0; }
  open(size,cx) {
    if (!size || this.session || this.busy) return;
    this.error=null;
    this.push({op:"start",width:size.width,height:size.height},cx);
  }
  push(command,cx) {
    if (this.error || (!this.busy && !this.session && command.op!=="start")) return;
    const last=this.queue[this.queue.length-1];
    if (last?.op==="scroll" && command.op==="scroll" && last.x===command.x && last.y===command.y) {
      last.deltaX+=command.deltaX; last.deltaY+=command.deltaY;
    } else if (last?.op==="resize" && command.op==="resize") this.queue[this.queue.length-1]=command;
    else if (command.op!=="frame" || (!this.busy && !this.queue.length)) this.queue.push(command);
    if (this.busy || !this.queue.length) return;
    this.busy=true;
    const generation=this.generation;
    cx.spawn(async task=>{
      try {
        while (this.queue.length && generation===this.generation) {
          const next=this.queue.shift();
          const value=await this.request({...next,session:this.session});
          if (generation!==this.generation) {
            if (next.op==="start" && value.session) this.endSession(value.session);
            return;
          }
          this.session=value.session || this.session;
          this.frame=value;
          this.onFrame?.(value,next.op);
          task.notify();
        }
      } catch (error) {
        if (generation===this.generation) {
          this.error=String(error).replace(/^Error:\s*/,"");
          this.queue=[];
          if (this.session) this.endSession(this.session);
          this.session=null;
        }
      } finally {
        if (generation===this.generation) { this.busy=false; task.notify(); }
      }
    });
  }
  endSession(session) { return this.request({op:"close",session}).catch(()=>{}); }
  close() {
    this.generation++;
    const session=this.session;
    this.session=null; this.frame=null; this.queue=[]; this.error=null; this.busy=false;
    if (session) return this.endSession(session);
  }
}
