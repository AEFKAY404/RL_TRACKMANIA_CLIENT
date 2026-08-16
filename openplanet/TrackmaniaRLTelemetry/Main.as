// Trackmania 2020 -> localhost telemetry source for the Windows Python bridge.
// Wire format: 16 native little-endian float32 values (64 bytes), documented
// in telemetry/telemetry_protocol.py. This plugin never controls the vehicle.

const string TELEMETRY_HOST = "127.0.0.1";
const uint16 TELEMETRY_PORT = 9000;
const uint TELEMETRY_PERIOD_MS = 50; // 20 Hz; lower to 20 or 10 for 50/100 Hz.

Net::Socket@ g_Server = null;
Net::Socket@ g_Client = null;

void CloseClient() {
    if (g_Client !is null) {
        g_Client.Close();
        @g_Client = null;
    }
}

void WriteUnavailable(MemoryBuffer@ buf) {
    for (uint i = 0; i < 13; i++) buf.Write(0.0f);
    buf.Write(0.0f); // is_running
    buf.Write(0.0f);
    buf.Write(0.0f);
}

bool WriteTelemetry(MemoryBuffer@ buf) {
    CTrackMania@ app = cast<CTrackMania>(GetApp());
    if (app is null) return false;
    CSmArenaClient@ playground = cast<CSmArenaClient>(app.CurrentPlayground);
    if (playground is null || playground.Arena is null
            || playground.Arena.Players.Length == 0) return false;

    CSmPlayer@ player = playground.Arena.Players[0];
    if (player is null) return false;
    CSmScriptPlayer@ api = cast<CSmScriptPlayer>(player.ScriptAPI);
    if (api is null) return false;

    bool finished = false;
    bool running = false;
    if (playground.GameTerminals.Length > 0) {
        auto sequence = playground.GameTerminals[0].UISequence_Current;
        finished = sequence == SGamePlaygroundUIConfig::EUISequence::Finish
            || sequence == SGamePlaygroundUIConfig::EUISequence::EndRound;
        running = sequence == SGamePlaygroundUIConfig::EUISequence::Playing;
    }

    // Speed, velocity, and position are direct game script API values.
    // AimYaw/AimPitch are radians.
    buf.Write(api.Speed);
    buf.Write(api.Velocity.x);
    buf.Write(api.Velocity.y);
    buf.Write(api.Velocity.z);
    buf.Write(api.Position.x);
    buf.Write(api.Position.y);
    buf.Write(api.Position.z);
    buf.Write(api.AimYaw);
    buf.Write(api.AimPitch);
    buf.Write(Math::NaN); // Stable CSmScriptPlayer API has no vehicle roll.

    // GameTime and StartTime are milliseconds. Clamp countdown/menu values.
    float raceTime = running
        ? Math::Max(0.0f, (float(playground.GameTime) - float(api.StartTime)) / 1000.0f)
        : 0.0f;
    buf.Write(raceTime);
    buf.Write(float(api.CurrentCheckpoint));
    buf.Write(finished ? 1.0f : 0.0f);
    buf.Write(running ? 1.0f : 0.0f);
    buf.Write(0.0f);
    buf.Write(0.0f);
    return true;
}

void Main() {
    @g_Server = Net::Socket();
    if (!g_Server.Listen(TELEMETRY_HOST, TELEMETRY_PORT)) {
        error("Could not listen on " + TELEMETRY_HOST + ":" + TELEMETRY_PORT);
        return;
    }
    print("RL telemetry listening on " + TELEMETRY_HOST + ":" + TELEMETRY_PORT);
    uint lastSend = 0;

    while (true) {
        if (g_Client is null && g_Server.CanRead()) {
            @g_Client = g_Server.Accept(0);
            if (g_Client !is null) print("RL telemetry Python client connected");
        }

        uint now = Time::Now;
        if (g_Client !is null && now - lastSend >= TELEMETRY_PERIOD_MS) {
            lastSend = now;
            if (g_Client.CanWrite()) {
                MemoryBuffer@ packet = MemoryBuffer(0);
                if (!WriteTelemetry(packet)) WriteUnavailable(packet);
                packet.Seek(0, 0);
                if (!g_Client.Write(packet)) {
                    print("RL telemetry client disconnected");
                    CloseClient();
                }
            }
        }
        yield();
    }
}

void OnDestroyed() {
    CloseClient();
    if (g_Server !is null) {
        g_Server.Close();
        @g_Server = null;
    }
}
