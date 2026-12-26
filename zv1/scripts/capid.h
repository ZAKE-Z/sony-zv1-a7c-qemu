/* Standalone volatile service for the ZV-1 snapshot. No SD/backup persistence.
 * Only use with the matching kemco reservation. Queue class identifies
 * the subsystem. Each request gets a fresh reply queue. */
#define TABLE_PA 0x02e40000u
#define TABLE_WORDS (5+1024*4)
#define CAP_QUEUE 0x4015e
static long shared_map(int fd,u32 size,u32 page)
{
    register long addr asm("r0")=0;
    register long len asm("r1")=size;
    register long prot asm("r2")=3;
    register long flags asm("r3")=1;
    register long file asm("r4")=fd;
    register long off asm("r5")=page;
    register long nr asm("r7")=192;
    asm volatile("svc 0" : "+r"(addr) : "r"(len),"r"(prot),"r"(flags),"r"(file),"r"(off),"r"(nr):"memory","cc");
    return addr;
}
static int answer(int fd,u32 *msg)
{
    u32 args[2]={msg[-1],(u32)msg};
    msg[-1]=CAP_QUEUE;
    msg[0]=1;
    msg[2]=msg[4]=msg[5]=0;
    msg[3]=msg[1]==0x1000 ? TABLE_PA : 0;
    asm volatile("dmb ish" ::: "memory");
    return sys3(54,fd,0x80000004,(long)args);
}
static int table_service(int fd,u32 base)
{
    char cmd[4096];
    const char pattern[]=" memrsv=128K@0x02e40000 ";
    int file=sys3(5,(long)"/proc/cmdline",0,0);
    int n=sys3(3,file,(long)cmd,sizeof(cmd)), found=0;
    for(int i=0;i+(int)sizeof(pattern)<=n;++i) {
        unsigned j=0;
        while(j<sizeof(pattern)-1 && cmd[i+j]==pattern[j]) ++j;
        if(j==sizeof(pattern)-1) found=1;
    }
    if(!found) return 10;
    int mem=sys3(5,(long)"/dev/mem",0x101002,0);
    if(mem<0) return 11;
    volatile u32 *table=(volatile u32*)shared_map(mem,65536,TABLE_PA>>12);
    if((u32)table>=0xfffff001u) return 12;
    for(unsigned i=0;i<TABLE_WORDS;i++) table[i]=0;
    table[0]=1024;
    table[1]=table[2]=table[3]=1023;
    u32 owner=0,*pending[8],count=0;
    sys3(4,1,(long)"CAP ready\n",10);
    for(;;) {
        u32 *msg=0;
        u32 recv[2]={(u32)&msg,~0u};
        u32 args[2]={CAP_QUEUE,(u32)recv};
        int rc=sys3(54,fd,0x80000007,(u32)args);
        if(rc) { show(rc); return 13; }
        if((u32)msg<base+12 || (u32)msg>base+0x100000-24) return 14;
        sys3(4,1,(long)"CAP req ",8);
        for(int i=-2;i<6;i++) show(msg[i]);
        sys3(4,1,(long)"\n",1);
        u32 client=msg[-1],op=msg[1];
        /* av-cam dispatches on word 1. Unused request tail is not always initialized. */
        if((msg[-2]&255)<2 || !(client>>16) || (client&0xf000)!=0x6000 || msg[0]) return 15;
        if(op==0x1001) {
            if(count>=8) return 16;
            if(owner) {pending[count++]=msg; continue;}
            owner=client>>16;
        } else if(op==0x1002) {
            if((client>>16)!=owner) return 17;
            for(unsigned i=0;i<TABLE_WORDS;i++) table[8192+i]=table[i];
            for(unsigned i=0;i<TABLE_WORDS;i++) if(table[8192+i]!=table[i]) return 18;
            owner=0;
        } else if(op!=0x1000) return 19;
        if(answer(fd,msg)) return 20;
        if(!owner && count) {
            owner=pending[0][-1]>>16;
            if(answer(fd,pending[0])) return 21;
            --count;
            for(u32 i=0;i<count;i++) pending[i]=pending[i+1];
        }
    }
}
