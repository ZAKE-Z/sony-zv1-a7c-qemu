/* Guest-side ZV-1 udate test for the snapshot runner. Linux ARM EABI. */
typedef unsigned int u32;
typedef unsigned short u16;
struct message {
    u32 size, reserved[3];
    u16 op, status, year;
    unsigned char month, day, hour, minute, second, pad;
    u16 subseconds, state, td, dst, area, reserved2, source, reserved3;
};
_Static_assert(sizeof(struct message)==44, "udate KIF length");
static int sys3(int nr, long a, long b, long c)
{
    register long r0 asm("r0") = a;
    register long r1 asm("r1") = b;
    register long r2 asm("r2") = c;
    register long r7 asm("r7") = nr;
    asm volatile("svc 0" : "+r"(r0) : "r"(r1),"r"(r2),"r"(r7) : "memory","cc");
    return r0;
}
static void show(u32 value)
{
    char line[9];
    for(int i=7;i>=0;--i,value>>=4) line[i]="0123456789abcdef"[value&15];
    line[8]=' ';
    sys3(4,1,(long)line,9);
}
static int send(int fd,struct message *msg)
{
    u32 args[2]={0x90013d,(u32)msg};
    msg->size=sizeof(*msg);
    msg->status=0x7fff;
    int res=sys3(54,fd,0x80000006,(long)args);
    show(res);
    show(msg->status);
    show(msg->state);
    show(msg->year);
    sys3(4,1,(long)"\n",1);
    return res || msg->status;
}
#include "capid.h"
/* Reproduce input.ko's 16-byte key message via the driver's shared pool. */
static int key_event(int fd, u32 base, u32 code, u32 value)
{
    u32 *payload=0;
    u32 alloc[3]={(u32)&payload,16,0};
    u32 args[2]={0x007a0020,(u32)alloc};
    int rc=sys3(54,fd,0x8000000a,(u32)args);
    show(rc);
    if (rc || (u32)payload < base+16 || (u32)payload > base+0x100000-16) return 1;
    payload[-1]=0x00410025;
    payload[0]=code;
    payload[1]=0;
    payload[2]=value;
    payload[3]=0;
    args[1]=(u32)payload;
    rc=sys3(54,fd,0x80000004,(u32)args);
    show(rc);
    return rc!=0;
}

asm(".global _start\n_start: mov r0, sp\n b guest_main");
void guest_main(u32 *stack)
{
    char action=stack[0]>1?*(char *)stack[2]:'r';
    u32 hold=160;
    if (stack[0]>2) { char *q=(char*)stack[3]; u32 v=0; while(*q>='0'&&*q<='9'){v=v*10+(*q-'0');q++;} if(v) hold=v; }
    int fd=sys3(5,(long)"/dev/uipc",2,0);
    show(fd);
    u32 info[4]={0};
    u32 init[2]={0,(u32)info};
    int init_rc=sys3(54,fd,0x80000010,(long)init);
    show(init_rc);
    if(fd<0 || init_rc || info[0]!=0x100000) sys3(1,2,0,0);
    show(info[0]);
    long addr=shared_map(fd,info[0],0);
    show(addr);
    if ((u32)addr >= 0xfffff001u) sys3(1,3,0,0);
    if (action=='t') sys3(1,table_service(fd,addr),0,0);
    u32 code = action=='m' ? 0x1ab : action=='a' ? 3 : action=='c' ? 0x15 :
               action=='d' ? 0x30 : action=='e' ? 0x1af : action=='f' ? 0x1ac : 0;
    if (action=='x') {
        u32 v=0; char *p=(char*)stack[2]+1;
        for (int i=0;i<4 && p[i];++i) {
            char ch=p[i]; v<<=4;
            v |= (ch>='0'&&ch<='9') ? ch-'0' : (ch>='a'&&ch<='f') ? ch-'a'+10 : (ch>='A'&&ch<='F') ? ch-'A'+10 : 0;
        }
        code=v;
    }
    if (code) {
        int error=key_event(fd,addr,code,1);
        u32 delay[2]={hold/1000,(hold%1000)*1000000};
        sys3(162,(u32)delay,0,0);
        error|=key_event(fd,addr,code,0);
        sys3(4,1,(long)"\n",1);
        sys3(1,error,0,0);
    }
    struct message m={.op=2};
    int err=fd<0 || send(fd,&m);
    if(!err && (action=='b' || action=='s')) {
        struct message set={.year=2026,.month=12,.day=24,.hour=12,.state=1,.area=1,.source=action=='b'?4:1};
        err=send(fd,&set);
        err |= send(fd,&m);
    }
    sys3(1,err,0,0);
}
void *memset(void *p, int c, unsigned n)
{
    volatile unsigned char *b=p;
    while(n--) *b++=c;
    return p;
}
