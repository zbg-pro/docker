package com.demo;

import java.util.ArrayList;
import java.util.List;

/**
 * 内存泄漏对照样本（用于验证 memleak 工具能正确识别「有泄漏」）。
 *
 * 原理：把自定义业务对象 LeakObj（每个带一块 byte[]）持续加进一个 static List，
 * 强引用永不释放 → 老年代只涨不跌、Full GC 也收不掉。这是最典型的「堆内泄漏」。
 *
 * 编译运行：
 *   javac -d demo demo/LeakDemo.java
 *   java -Xmx512m -cp demo com.demo.LeakDemo
 *
 * 可调参数（-D 系统属性）：
 *   -DchunkKb=200   每个对象带多少 KB（默认 200）
 *   -DsleepMs=100   每次新增间隔毫秒（默认 100，即约 2MB/s）
 */
public class LeakDemo {
    static final List<LeakObj> LEAK = new ArrayList<>();

    public static class LeakObj {
        byte[] payload;
        public LeakObj(int kb) {
            payload = new byte[kb * 1024];
        }
    }

    public static void main(String[] args) throws Exception {
        int chunkKb = Integer.parseInt(System.getProperty("chunkKb", "200"));
        long sleepMs = Long.parseLong(System.getProperty("sleepMs", "100"));
        long n = 0;
        System.out.println("LeakDemo start: chunkKb=" + chunkKb + " sleepMs=" + sleepMs);
        while (true) {
            LEAK.add(new LeakObj(chunkKb));
            n++;
            if (n % 20 == 0) {
                System.err.println("leaked " + LEAK.size() + " objects, ~" + (LEAK.size() * chunkKb / 1024) + " MB");
            }
            Thread.sleep(sleepMs);
        }
    }
}
