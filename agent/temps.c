#include <CoreFoundation/CoreFoundation.h>
#include <stdio.h>
typedef struct __C *C; typedef struct __S *S; typedef struct __E *E;
C IOHIDEventSystemClientCreate(CFAllocatorRef);
int IOHIDEventSystemClientSetMatching(C, CFDictionaryRef);
CFArrayRef IOHIDEventSystemClientCopyServices(C);
CFTypeRef IOHIDServiceClientCopyProperty(S, CFStringRef);
E IOHIDServiceClientCopyEvent(S, int64_t, int32_t, int64_t);
double IOHIDEventGetFloatValue(E, int32_t);
int main(void){
  int page=0xff00, use=5;
  CFNumberRef p=CFNumberCreate(0,kCFNumberIntType,&page), u=CFNumberCreate(0,kCFNumberIntType,&use);
  const void *k[]={CFSTR("PrimaryUsagePage"),CFSTR("PrimaryUsage")}, *v[]={p,u};
  CFDictionaryRef m=CFDictionaryCreate(0,k,v,2,&kCFTypeDictionaryKeyCallBacks,&kCFTypeDictionaryValueCallBacks);
  C c=IOHIDEventSystemClientCreate(0); IOHIDEventSystemClientSetMatching(c,m);
  CFArrayRef s=IOHIDEventSystemClientCopyServices(c); if(!s) return 1;
  for(CFIndex i=0;i<CFArrayGetCount(s);i++){
    S x=(S)CFArrayGetValueAtIndex(s,i); E e=IOHIDServiceClientCopyEvent(x,15,0,0); if(!e) continue;
    char n[128]="?"; CFStringRef name=IOHIDServiceClientCopyProperty(x,CFSTR("Product"));
    if(name) CFStringGetCString(name,n,sizeof n,kCFStringEncodingUTF8);
    printf("%.1f\t%s\n",IOHIDEventGetFloatValue(e,15<<16),n);
  }
  return 0;
}
