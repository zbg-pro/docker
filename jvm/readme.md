分析内存泄漏：
## jstat -gcutil <pid> 1000
## jmap -histo <pid>
## jcmd <pid> GC.run

## 对比业务和map里面的内容，区分引用数量和占用大小；
## 观察内存使用曲线变化
