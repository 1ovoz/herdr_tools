import { writeTextFile } from "herdr";

// Keep one ordered command stream per document. A resize or wheel burst only
// needs its final geometry/distance, while each click and keystroke is distinct.
export class DocumentPlay {
  constructor(request,onFrame) { this.request=request; this.onFrame=onFrame; this.queue=[]; this.generation=0; }
  open(size,cx) {
    if (!size || this.session || this.busy) return;
    this.error=null;
    this.frameDelay=1200;
    this.nextFrame=0;
    this.push({op:"start",width:size.width,height:size.height},cx);
  }
  tick(visible,cx) {
    if (!this.session) return;
    const now=Date.now();
    if (this.lease && !this.renewing && now >= (this.nextRenew || 0)) {
      this.nextRenew=now+2000;
      this.renewing=true;
      // Compare with the existing empty marker. A late callback cannot recreate
      // a closed session directory or overwrite an explicit close.
      writeTextFile(this.lease,"","").catch(()=>{}).finally(()=>{this.renewing=false;});
    }
    if (visible && now >= this.nextFrame) this.push({op:"frame"},cx);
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
          let value=await this.request({...next,session:this.session,...(next.op==="start"?{leased:true}:{})});
          if (generation!==this.generation) {
            if (next.op==="start" && value.session) this.endSession(value.session,value.lease);
            return;
          }
          this.session=value.session || this.session;
          if (next.op==="start" && value.lease) {
            this.lease=value.lease;
            value=await this.request({op:"frame",session:this.session,initial:true});
            if (generation!==this.generation) return;
          }
          const unchanged=next.op==="frame" && this.frame?.image===value.image &&
            this.frame.pagePath===value.pagePath && this.frame.scrollX===value.scrollX && this.frame.scrollY===value.scrollY &&
            this.frame.documentWidth===value.documentWidth && this.frame.documentHeight===value.documentHeight;
          this.frameDelay=unchanged?Math.min(8000,this.frameDelay*2):1200;
          this.nextFrame=Date.now()+this.frameDelay;
          this.frame=value;
          if (unchanged) continue;
          this.onFrame?.(value,next.op);
          task.notify();
        }
      } catch (error) {
        if (generation===this.generation) {
          this.error=String(error).replace(/^Error:\s*/,"");
          this.queue=[];
          if (this.session) this.endSession(this.session,this.lease);
          this.session=null; this.lease=null;
        }
      } finally {
        if (generation===this.generation) { this.busy=false; if (this.error) task.notify(); }
      }
    });
  }
  endSession(session,lease) {
    if (lease) return writeTextFile(lease,"closed","").catch(()=>{});
    return this.request({op:"close",session}).catch(()=>{});
  }
  close() {
    this.generation++;
    const session=this.session,lease=this.lease;
    this.session=null; this.lease=null; this.frame=null; this.queue=[]; this.error=null; this.busy=false;
    if (session) return this.endSession(session,lease);
  }
}
