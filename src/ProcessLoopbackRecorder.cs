// ProcessLoopbackRecorder —— Windows 进程级音频捕获（Process Loopback API）
//
// 用途：只录指定进程的音频输出，与声音最终输出到耳机/音箱无关。
//       是「不碰平台协议、只从播放器这一侧截流」方案的采集端。
//
// 原理：Windows 10 2004+ (build 19041+) 提供 AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK，
//       以 VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK 激活一个虚拟设备，
//       只在该进程激活时才把它的音频混进来。
//
// 编译：csc /nologo /out:ProcessLoopbackRecorder.exe ProcessLoopbackRecorder.cs
// 用法：ProcessLoopbackRecorder.exe <pid> <out.wav> [秒数]
// 依赖：只用系统 COM/WASAPI，无第三方库。

using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

internal static class Program
{
    const uint PROCESS_LOOPBACK_MODE_INCLUDE = 1;
    const int AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 0x194;
    const int VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = unchecked((int)0x1FFFFFF);
    const uint AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000;
    const uint AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000;
    const int AUDCLNT_SHAREMODE_SHARED = 0;
    const int S_OK = 0;
    const int S_FALSE = 1;
    const int E_NOTIMPL = unchecked((int)0x80004001);
    const int AUDCLNT_BUFFERFLAGS_SILENT = 0x2;

    [Flags]
    enum AudioClientBufferFlags : uint { NONE = 0, DATA_DISCONTINUITY = 1, SILENT = 2, TIMESTAMP_ERROR = 4 }

    [StructLayout(LayoutKind.Sequential)]
    struct AUDIOCLIENT_ACTIVATION_PARAMS
    {
        public int ActivationType;
        public uint ProcessLoopbackMode;
        public uint TargetProcessId;
        public uint TargetProcessStreamId;
        public int GetBufferSize;
        public IntPtr GetBuffer;
    }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    struct PROPVARIANT
    {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr pointer;
        [FieldOffset(16)] public long value;
    }

    [ComImport, Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioClient
    {
        int Initialize(int ShareMode, uint StreamFlags, int BufferDuration, int Periodicity,
                       IntPtr Format, out IntPtr SessionId);
        int GetBufferSize(out int NumBufferFrames);
        int GetStreamLatency(out long Latency);
        int GetCurrentPadding(out int NumPaddingFrames);
        int IsFormatSupported(int ShareMode, IntPtr Format, out IntPtr ClosestMatch);
        int GetMixFormat(out IntPtr DeviceFormat);
        int GetDevicePeriod(out long DefaultPeriod, out long MinimumPeriod);
        int Start();
        int Stop();
        int Reset();
        int SetEventHandle(IntPtr EventHandle);
        int GetService(ref Guid Uuid, out IntPtr Interface);
        int Release();
    }

    [ComImport, Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioCaptureClient
    {
        int GetBuffer(out IntPtr Data, out int NumFramesToRead,
                      out AudioClientBufferFlags Flags, out long AudioTimestamp);
        int ReleaseBuffer(int NumFramesRead);
        int GetNextPacketSize(out int NumFramesInNextPacket);
    }

    [ComImport, Guid("41D949AB-9861-444A-80F6-C261334DA5EB"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IActivateAudioInterfaceCompletionHandler
    {
        void Activate(REF_ACTIVATION_RESULT Result);
    }

    [StructLayout(LayoutKind.Sequential)]
    struct REF_ACTIVATION_RESULT
    {
        public int hr;
        public IntPtr pInterface;
    }

    [ComImport, Guid("0000000C-0000-0000-C000-000000000046")]
    class MMDeviceEnumeratorComObject { }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator
    {
        int EnumAudioEndpoints(int dataFlow, int stateMask, out object collection);
        int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
        int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string pwstrId, out IMMDevice device);
        int RegisterEndpointNotificationCallback(IntPtr client);
        int UnregisterEndpointNotificationCallback(IntPtr client);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice
    {
        int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams,
                     [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
        int OpenPropertyStore(int stgmAccess, out IntPtr properties);
        int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
        int GetState(out int state);
    }

    // 实际捕获循环
    sealed class Capture : IActivateAudioInterfaceCompletionHandler
    {
        public IAudioClient Client;
        public IAudioCaptureClient CaptureClient;
        public int NumBufferFrames;
        public int BytesPerFrame;
        public int Format = 0;   // 0 = PCM, 1 = IEEE float
        public int BitsPerSample;
        public int Channels;

        public void Activate(REF_ACTIVATION_RESULT result)
        {
            try
            {
                if (result.hr != 0 || result.pInterface == IntPtr.Zero)
                {
                    Console.Error.WriteLine("Activate 回调失败 hr=0x{0:X8}", result.hr);
                    return;
                }
                object o = Marshal.GetObjectForIUnknown(result.pInterface);
                Client = (IAudioClient)o;
                Marshal.Release(result.pInterface);

            int hr;
            IntPtr sessionId;
            hr = Client.Initialize(AUDCLNT_SHAREMODE_SHARED,
                                       AUDCLNT_STREAMFLAGS_LOOPBACK, 0, 0, IntPtr.Zero,
                                       out sessionId);
            if (hr != 0 && hr != S_FALSE)
            {
                Console.Error.WriteLine("Initialize 失败 hr=0x{0:X8}", hr);
                return;
            }
            IntPtr mix = IntPtr.Zero;
            hr = Client.GetMixFormat(out mix);
            if (hr != 0 || mix == IntPtr.Zero)
            {
                Console.Error.WriteLine("GetMixFormat 失败 hr=0x{0:X8}", hr);
                return;
            }
            // WAVEFORMATEX: wFormatTag(2) nChannels(2) nSamplesPerSec(4) nAvgBytesPerSec(4)
            //                nBlockAlign(2) wBitsPerSample(2) cbSize(2)
            int wFormatTag = Marshal.ReadInt16(mix, 0);
            Channels = Marshal.ReadInt16(mix, 2);
            int rate = Marshal.ReadInt32(mix, 4);
            int blockAlign = Marshal.ReadInt16(mix, 12);
            BitsPerSample = Marshal.ReadInt16(mix, 14);
            BytesPerFrame = blockAlign;
            Format = (wFormatTag == 3) ? 1 : 0;   // 3 = IEEE float
            Console.WriteLine("格式: tag={0} ch={1} rate={2} bits={3} blockAlign={4}",
                wFormatTag, Channels, rate, BitsPerSample, blockAlign);
            Marshal.FreeHGlobal(mix);

            Client.GetBufferSize(out NumBufferFrames);
            Guid iidCapture = new Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317");
            IntPtr p = IntPtr.Zero;
            hr = Client.GetService(ref iidCapture, out p);
            if (hr != 0)
            {
                Console.Error.WriteLine("GetService 失败 hr=0x{0:X8}", hr);
                return;
            }
            CaptureClient = (IAudioCaptureClient)Marshal.GetObjectForIUnknown(p);
            Marshal.Release(p);
            Client.Start();
            Console.WriteLine("已启动捕获");
        }
    }

    static int Main(string[] args)
    {
        try
        {
            return Run(args);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("异常: " + ex.GetType().FullName);
            try { Console.Error.WriteLine("  HRESULT = 0x{0:X8}", ex.HResult); } catch { }
            try { Console.Error.WriteLine("  Message = " + ex.Message); } catch { }
            try { Console.Error.WriteLine("  Stack = " + ex.StackTrace); } catch { }
            return 9;
        }
    }

    static int Run(string[] args)
    {
        if (args.Length < 2)
        {
            Console.Error.WriteLine("用法: ProcessLoopbackRecorder <pid> <out.wav> [秒数]");
            return 2;
        }
        uint pid = uint.Parse(args[0]);
        string outPath = args[1];
        int seconds = args.Length > 2 ? int.Parse(args[2]) : 30;

        // 1) 激活 process loopback 虚拟设备
        var enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
        IMMDevice dev;
        int hr = enumerator.GetDefaultAudioEndpoint(0 /* eRender */, 1 /* eMultimedia */, out dev);
        if (hr != 0) { Console.Error.WriteLine("GetDefaultAudioEndpoint 失败 0x{0:X8}", hr); return 3; }

        var actParams = new AUDIOCLIENT_ACTIVATION_PARAMS
        {
            ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
            ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE,
            TargetProcessId = pid,
            TargetProcessStreamId = 0,
            GetBufferSize = 0,
            GetBuffer = IntPtr.Zero
        };
        int size = Marshal.SizeOf(typeof(AUDIOCLIENT_ACTIVATION_PARAMS));
        IntPtr pParams = Marshal.AllocHGlobal(size);
        Marshal.StructureToPtr(actParams, pParams, false);

        var pv = new PROPVARIANT { vt = 31 /* VT_BLOB */, pointer = pParams, value = size };
        // 用 AllocHGlobal 放 PROPVARIANT，避免 C# 5 的 unsafe 上下文要求
        IntPtr pVariant = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(PROPVARIANT)));
        Marshal.StructureToPtr(pv, pVariant, false);

        var handler = new Capture();
        Guid iidHandler = new Guid("41D949AB-9861-444A-80F6-C261334DA5EB");
        // IMMDevice.Activate 的 pActivationParams 是 PROPVARIANT*
        object handlerObj;
        hr = dev.Activate(ref iidHandler, 1 /* CLSCTX_INPROC_SERVER */,
                          pVariant, out handlerObj);
        Marshal.FreeHGlobal(pVariant);
        Marshal.FreeHGlobal(pParams);
        if (hr != 0) { Console.Error.WriteLine("Activate 失败 0x{0:X8}", hr); return 4; }

        // 等异步回调完成
        for (int i = 0; i < 100 && handler.CaptureClient == null; i++) Thread.Sleep(50);
        if (handler.CaptureClient == null)
        {
            Console.Error.WriteLine("激活超时（系统可能不支持 PROCESS_LOOPBACK）");
            return 5;
        }

        // 2) 写 WAV
        int bps = handler.Channels * handler.BitsPerSample / 8;
        int rate = 48000;   // 占位，稍后用实际值修正
        // 重新取一次 rate
        // (GetMixFormat 已在回调里用过，这里从 AudioClient 再取一次)
        IntPtr mix = IntPtr.Zero;
        if (handler.Client.GetMixFormat(out mix) == 0 && mix != IntPtr.Zero)
        {
            rate = Marshal.ReadInt32(mix, 4);
            Marshal.FreeHGlobal(mix);
        }

        using (var fs = new FileStream(outPath, FileMode.Create, FileAccess.Write))
        using (var bw = new BinaryWriter(fs))
        {
            int dataSize = 0;
            bw.Write(Encoding_ASCII("RIFF"));
            bw.Write(0);
            bw.Write(Encoding_ASCII("WAVE"));
            bw.Write(Encoding_ASCII("fmt "));
            bw.Write(16);
            bw.Write((short)(handler.Format == 1 ? 3 : 1));   // 3=float, 1=pcm
            bw.Write((short)handler.Channels);
            bw.Write(rate);
            bw.Write(rate * bps);
            bw.Write((short)(handler.Channels * handler.BitsPerSample / 8));
            bw.Write((short)handler.BitsPerSample);
            bw.Write(Encoding_ASCII("data"));
            bw.Write(0);

            DateTime end = DateTime.UtcNow.AddSeconds(seconds);
            while (DateTime.UtcNow < end)
            {
                int avail = 0;
                if (handler.CaptureClient.GetNextPacketSize(out avail) == 0 && avail > 0)
                {
                    IntPtr data;
                    int frames;
                    AudioClientBufferFlags flags;
                    long ts;
                    int hr2 = handler.CaptureClient.GetBuffer(out data, out frames, out flags, out ts);
                    if (hr2 == 0)
                    {
                        int bytes = frames * handler.BytesPerFrame;
                        if ((flags & AudioClientBufferFlags.SILENT) == 0)
                        {
                            byte[] buf = new byte[bytes];
                            Marshal.Copy(data, buf, 0, bytes);
                            bw.Write(buf);
                            dataSize += bytes;
                        }
                        handler.CaptureClient.ReleaseBuffer(frames);
                    }
                }
                else Thread.Sleep(5);
            }

            bw.Flush();
            fs.Position = 4;
            bw.Write(dataSize + 36);
            fs.Position = 40;
            bw.Write(dataSize);
        }
        Console.WriteLine("已写入 {0}  ({1} 字节音频)", outPath, new FileInfo(outPath).Length);
        return 0;
    }

    static byte[] Encoding_ASCII(string s) { return System.Text.Encoding.ASCII.GetBytes(s); }
}
