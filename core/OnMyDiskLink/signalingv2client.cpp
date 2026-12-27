#include "signalingv2client.h"

#include <QCryptographicHash>
#include <QDateTime>
#include <QDebug>
#include <QJsonDocument>
#include <QMetaObject>
#include <QUrl>
#include <QUrlQuery>

#include <openssl/evp.h>
#include <openssl/rand.h>

#include <algorithm>
#include <cstring>

namespace {
constexpr qint64 kPongWatchdogMs = 35000;
constexpr int kDefaultHeartbeatMs = 25000;
}

SignalingV2Client::SignalingV2Client(QObject *parent)
    : QObject(parent)
{
#ifdef P2P_ENABLED
    m_alive = std::make_shared<bool>(true);
#endif
    connect(&m_heartbeatTimer, &QTimer::timeout, this, &SignalingV2Client::onHeartbeatTick);
    m_reconnectTimer.setSingleShot(true);
    connect(&m_reconnectTimer, &QTimer::timeout, this, &SignalingV2Client::onReconnectTick);
}

SignalingV2Client::~SignalingV2Client()
{
    stop();
#ifdef P2P_ENABLED
    if (m_alive)
        *m_alive = false;
#endif
}

QString SignalingV2Client::toBase64Url(const QByteArray &raw)
{
    QByteArray b64 = raw.toBase64(QByteArray::Base64UrlEncoding | QByteArray::OmitTrailingEquals);
    return QString::fromLatin1(b64);
}

QString SignalingV2Client::computePubKeyHash(const QByteArray &pubKey32)
{
    if (pubKey32.size() != 32)
        return QString();
    // Must match web/src/lib/dtls-binding.js: SHA-256("ed25519:" + base64url(pubKey32))[:16]
    const QByteArray input = QByteArrayLiteral("ed25519:") + toBase64Url(pubKey32).toLatin1();
    const QByteArray digest = QCryptographicHash::hash(input, QCryptographicHash::Sha256);
    return QString::fromLatin1(digest.toHex().left(16));
}

QByteArray SignalingV2Client::generateEd25519Seed()
{
    QByteArray seed(32, 0);
    if (RAND_bytes(reinterpret_cast<unsigned char *>(seed.data()), 32) != 1) {
        qWarning() << "[SignalingV2] RAND_bytes failed generating Ed25519 seed";
        return QByteArray();
    }
    return seed;
}

QByteArray SignalingV2Client::deriveEd25519PublicKey(const QByteArray &seed32)
{
    if (seed32.size() != 32)
        return QByteArray();

    EVP_PKEY *pkey = EVP_PKEY_new_raw_private_key(
        EVP_PKEY_ED25519, nullptr,
        reinterpret_cast<const unsigned char *>(seed32.constData()), 32);
    if (!pkey)
        return QByteArray();

    unsigned char pub[32];
    size_t pubLen = sizeof(pub);
    QByteArray out;
    if (EVP_PKEY_get_raw_public_key(pkey, pub, &pubLen) == 1 && pubLen == 32) {
        out = QByteArray(reinterpret_cast<const char *>(pub), 32);
    }
    EVP_PKEY_free(pkey);
    return out;
}

QByteArray SignalingV2Client::signEd25519(const QByteArray &seed32, const QByteArray &message)
{
    if (seed32.size() != 32)
        return QByteArray();

    EVP_PKEY *pkey = EVP_PKEY_new_raw_private_key(
        EVP_PKEY_ED25519, nullptr,
        reinterpret_cast<const unsigned char *>(seed32.constData()), 32);
    if (!pkey)
        return QByteArray();

    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    QByteArray sig;
    if (ctx) {
        if (EVP_DigestSignInit(ctx, nullptr, nullptr, nullptr, pkey) == 1) {
            size_t sigLen = 64;
            sig.resize(64);
            if (EVP_DigestSign(ctx,
                               reinterpret_cast<unsigned char *>(sig.data()), &sigLen,
                               reinterpret_cast<const unsigned char *>(message.constData()),
                               static_cast<size_t>(message.size())) != 1 || sigLen != 64) {
                sig.clear();
            }
        }
        EVP_MD_CTX_free(ctx);
    }
    EVP_PKEY_free(pkey);
    return sig;
}

void SignalingV2Client::setUrls(const QStringList &urls)
{
    m_urls.clear();
    for (const QString &u : urls) {
        const QString trimmed = u.trimmed();
        if (trimmed.startsWith(QLatin1String("wss://")) || trimmed.startsWith(QLatin1String("ws://"))) {
            m_urls.append(trimmed);
        }
    }
    m_urlIndex = 0;
}

void SignalingV2Client::setIdentity(const QString &linkId, const QByteArray &ed25519Seed32)
{
    m_linkId = linkId.trimmed();
    m_ed25519Seed = ed25519Seed32;
    m_ed25519Pub = deriveEd25519PublicKey(m_ed25519Seed);
}

void SignalingV2Client::setMeta(const QJsonObject &meta)
{
    m_meta = meta;
}

void SignalingV2Client::setDiscoverable(bool discoverable)
{
    m_discoverable = discoverable;
}

void SignalingV2Client::start()
{
#ifndef P2P_ENABLED
    qWarning() << "[SignalingV2] P2P_ENABLED is not defined; cannot start WebSocket signaling";
    return;
#else
    if (m_urls.isEmpty()) {
        qWarning() << "[SignalingV2] No signaling URLs configured";
        return;
    }
    if (m_ed25519Seed.size() != 32 || m_ed25519Pub.size() != 32) {
        m_ed25519Seed = generateEd25519Seed();
        m_ed25519Pub = deriveEd25519PublicKey(m_ed25519Seed);
    }
    m_started = true;
    m_reconnectAttempt = 0;
    connectNext();
#endif
}

void SignalingV2Client::stop()
{
    m_started = false;
    m_registered = false;
    m_heartbeatTimer.stop();
    m_reconnectTimer.stop();
    teardownSocket();
}

void SignalingV2Client::teardownSocket()
{
#ifdef P2P_ENABLED
    std::shared_ptr<rtc::WebSocket> old;
    {
        std::lock_guard<std::mutex> lock(m_wsMutex);
        old.swap(m_ws);
    }
    if (old) {
        try {
            old->resetCallbacks();
            old->forceClose();
        } catch (...) {}
    }
#endif
}

void SignalingV2Client::connectNext()
{
#ifdef P2P_ENABLED
    if (!m_started || m_urls.isEmpty())
        return;

    teardownSocket();
    m_registered = false;
    m_heartbeatTimer.stop();

    const QString baseUrl = m_urls.at(m_urlIndex % m_urls.size());
    m_activeUrl = baseUrl;

    QUrl url(baseUrl);
    if (!m_linkId.isEmpty()) {
        QUrlQuery query(url);
        query.removeAllQueryItems(QStringLiteral("linkId"));
        query.addQueryItem(QStringLiteral("linkId"), m_linkId);
        url.setQuery(query);
    }
    const std::string fullUrl = url.toString().toStdString();

    rtc::WebSocket::Configuration cfg;
    cfg.pingInterval = std::chrono::milliseconds(0); // App-level "ping"/"pong" watchdog handles keepalive
    cfg.connectionTimeout = std::chrono::milliseconds(10000);

    auto ws = std::make_shared<rtc::WebSocket>(cfg);
    auto alive = m_alive;
    std::weak_ptr<rtc::WebSocket> weakWs = ws;

    ws->onOpen([this, alive, baseUrl]() {
        if (!*alive) return;
        qInfo() << "[SignalingV2] WebSocket opened:" << baseUrl;
    });

    ws->onMessage([this, alive, weakWs](rtc::message_variant data) {
        if (!*alive) return;
        if (!std::holds_alternative<std::string>(data))
            return;
        const std::string &str = std::get<std::string>(data);
        QString text = QString::fromUtf8(str.data(), static_cast<int>(str.size()));
        QMetaObject::invokeMethod(this, [this, alive, weakWs, text]() {
            if (!*alive) return;
            {
                std::lock_guard<std::mutex> lock(m_wsMutex);
                if (!m_ws || m_ws != weakWs.lock())
                    return;
            }
            handleIncomingText(text);
        }, Qt::QueuedConnection);
    });

    ws->onError([this, alive, weakWs](std::string err) {
        if (!*alive) return;
        QString qErr = QString::fromStdString(err);
        QMetaObject::invokeMethod(this, [this, alive, weakWs, qErr]() {
            if (!*alive) return;
            {
                std::lock_guard<std::mutex> lock(m_wsMutex);
                if (!m_ws || m_ws != weakWs.lock())
                    return;
            }
            qWarning() << "[SignalingV2] WebSocket error:" << qErr;
        }, Qt::QueuedConnection);
    });

    ws->onClosed([this, alive, weakWs]() {
        if (!*alive) return;
        QMetaObject::invokeMethod(this, [this, alive, weakWs]() {
            if (!*alive) return;
            {
                std::lock_guard<std::mutex> lock(m_wsMutex);
                if (!m_ws || m_ws != weakWs.lock())
                    return;
                m_ws.reset();
            }
            const bool wasReg = m_registered;
            m_registered = false;
            m_heartbeatTimer.stop();
            qWarning() << "[SignalingV2] WebSocket closed:" << m_activeUrl;
            if (wasReg) {
                emit disconnected(QStringLiteral("closed"));
            }
            if (m_started) {
                m_urlIndex = (m_urlIndex + 1) % m_urls.size();
                scheduleReconnect();
            }
        }, Qt::QueuedConnection);
    });

    {
        std::lock_guard<std::mutex> lock(m_wsMutex);
        m_ws = ws;
    }

    try {
        qInfo() << "[SignalingV2] Connecting to" << url.toString();
        ws->open(fullUrl);
    } catch (const std::exception &e) {
        qWarning() << "[SignalingV2] open() failed:" << e.what();
        teardownSocket();
        m_urlIndex = (m_urlIndex + 1) % m_urls.size();
        scheduleReconnect();
    }
#endif
}

void SignalingV2Client::scheduleReconnect()
{
    if (!m_started || m_reconnectTimer.isActive())
        return;
    const int step = std::min(m_reconnectAttempt++, 5);
    const int delayMs = std::min(30000, 1000 * (1 << step));
    qInfo() << "[SignalingV2] Reconnecting in" << delayMs << "ms (next URL index:" << m_urlIndex << ")";
    m_reconnectTimer.start(delayMs);
}

void SignalingV2Client::onReconnectTick()
{
    if (m_started)
        connectNext();
}

void SignalingV2Client::onHeartbeatTick()
{
    if (!m_registered) {
        m_heartbeatTimer.stop();
        return;
    }
    const qint64 nowMs = QDateTime::currentMSecsSinceEpoch();
    if (m_lastPongMs > 0 && (nowMs - m_lastPongMs) > kPongWatchdogMs) {
        qWarning() << "[SignalingV2] Pong watchdog expired (" << (nowMs - m_lastPongMs)
                   << "ms), forcing reconnect";
        m_registered = false;
        m_heartbeatTimer.stop();
        teardownSocket();
        emit disconnected(QStringLiteral("pong_timeout"));
        if (m_started) {
            m_urlIndex = (m_urlIndex + 1) % m_urls.size();
            scheduleReconnect();
        }
        return;
    }
    sendRawText("ping");
}

bool SignalingV2Client::sendRawText(const std::string &text)
{
#ifdef P2P_ENABLED
    std::shared_ptr<rtc::WebSocket> ws;
    {
        std::lock_guard<std::mutex> lock(m_wsMutex);
        ws = m_ws;
    }
    if (!ws || !ws->isOpen())
        return false;
    try {
        return ws->send(text);
    } catch (const std::exception &e) {
        qWarning() << "[SignalingV2] send() failed:" << e.what();
        return false;
    }
#else
    Q_UNUSED(text)
    return false;
#endif
}

void SignalingV2Client::handleIncomingText(const QString &text)
{
    if (text == QLatin1String("pong")) {
        m_lastPongMs = QDateTime::currentMSecsSinceEpoch();
        return;
    }

    QJsonParseError err;
    QJsonDocument doc = QJsonDocument::fromJson(text.toUtf8(), &err);
    if (err.error != QJsonParseError::NoError || !doc.isObject())
        return;

    const QJsonObject msg = doc.object();
    const QString type = msg.value(QStringLiteral("type")).toString();

    if (type == QLatin1String("pong")) {
        m_lastPongMs = QDateTime::currentMSecsSinceEpoch();
        return;
    }

    if (type == QLatin1String("challenge")) {
        const QString nonce = msg.value(QStringLiteral("nonce")).toString();
        const qint64 ts = msg.value(QStringLiteral("ts")).toVariant().toLongLong();
        const QString assignedId = msg.value(QStringLiteral("linkId")).toString();
        const QString effectiveId = !assignedId.isEmpty() ? assignedId : m_linkId;
        m_linkId = effectiveId;

        const QByteArray payload = QStringLiteral("direct-gw-v2\n%1\n%2\n%3")
                                       .arg(nonce, effectiveId, QString::number(ts))
                                       .toUtf8();
        const QByteArray sig = signEd25519(m_ed25519Seed, payload);
        if (sig.isEmpty()) {
            qWarning() << "[SignalingV2] Failed to sign registration challenge";
            teardownSocket();
            return;
        }

        QJsonObject reg;
        reg[QStringLiteral("type")] = QStringLiteral("register");
        reg[QStringLiteral("linkId")] = effectiveId;
        reg[QStringLiteral("alg")] = QStringLiteral("ed25519");
        reg[QStringLiteral("pubKey")] = toBase64Url(m_ed25519Pub);
        reg[QStringLiteral("sig")] = toBase64Url(sig);
        reg[QStringLiteral("role")] = QStringLiteral("node");
        reg[QStringLiteral("discoverable")] = m_discoverable;
        reg[QStringLiteral("meta")] = m_meta;

        const QByteArray raw = QJsonDocument(reg).toJson(QJsonDocument::Compact);
        sendRawText(std::string(raw.constData(), static_cast<size_t>(raw.size())));
        return;
    }

    if (type == QLatin1String("registered")) {
        m_registered = true;
        m_reconnectAttempt = 0;
        m_lastPongMs = QDateTime::currentMSecsSinceEpoch();
        const int hb = msg.value(QStringLiteral("heartbeatMs")).toInt(kDefaultHeartbeatMs);
        m_heartbeatMs = std::max(5000, std::min(60000, hb));
        m_heartbeatTimer.start(m_heartbeatMs);
        const QString gwId = msg.value(QStringLiteral("gatewayId")).toString();
        qInfo() << "[SignalingV2] Registered as" << m_linkId << "on gateway" << gwId;
        emit registered(m_linkId, gwId);
        return;
    }

    if (type == QLatin1String("error")) {
        qWarning() << "[SignalingV2] Gateway error:"
                   << msg.value(QStringLiteral("code")).toString()
                   << msg.value(QStringLiteral("message")).toString();
        return;
    }

    if (type == QLatin1String("peer_offline")) {
        emit peerOffline(msg.value(QStringLiteral("to")).toString(),
                         msg.value(QStringLiteral("tunnelId")).toString());
        return;
    }

    if (type == QLatin1String("room_peers") ||
        type == QLatin1String("peer_joined") ||
        type == QLatin1String("peer_left")) {
        emit roomEvent(type, msg.value(QStringLiteral("room")).toString(), msg);
        return;
    }

    // Signaling relay envelope: open, offer, answer, candidate, done, close
    if (type == QLatin1String("open") ||
        type == QLatin1String("offer") ||
        type == QLatin1String("answer") ||
        type == QLatin1String("candidate") ||
        type == QLatin1String("done") ||
        type == QLatin1String("close")) {
        emit signalReceived(type,
                            msg.value(QStringLiteral("from")).toString(),
                            msg.value(QStringLiteral("tunnelId")).toString(),
                            msg.value(QStringLiteral("payload")));
    }
}

bool SignalingV2Client::sendSignal(const QString &type,
                                   const QString &to,
                                   const QString &tunnelId,
                                   const QJsonValue &payload)
{
    if (!m_registered || to.isEmpty())
        return false;
    QJsonObject msg;
    msg[QStringLiteral("type")] = type;
    msg[QStringLiteral("to")] = to;
    msg[QStringLiteral("tunnelId")] = tunnelId;
    msg[QStringLiteral("payload")] = payload;
    const QByteArray raw = QJsonDocument(msg).toJson(QJsonDocument::Compact);
    return sendRawText(std::string(raw.constData(), static_cast<size_t>(raw.size())));
}

bool SignalingV2Client::joinRoom(const QString &room, const QJsonObject &meta)
{
    if (!m_registered || room.isEmpty())
        return false;
    QJsonObject msg;
    msg[QStringLiteral("type")] = QStringLiteral("join");
    msg[QStringLiteral("room")] = room;
    msg[QStringLiteral("meta")] = meta;
    const QByteArray raw = QJsonDocument(msg).toJson(QJsonDocument::Compact);
    return sendRawText(std::string(raw.constData(), static_cast<size_t>(raw.size())));
}

bool SignalingV2Client::leaveRoom(const QString &room)
{
    if (!m_registered || room.isEmpty())
        return false;
    QJsonObject msg;
    msg[QStringLiteral("type")] = QStringLiteral("leave");
    msg[QStringLiteral("room")] = room;
    const QByteArray raw = QJsonDocument(msg).toJson(QJsonDocument::Compact);
    return sendRawText(std::string(raw.constData(), static_cast<size_t>(raw.size())));
}
