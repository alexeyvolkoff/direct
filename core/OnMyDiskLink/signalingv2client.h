#ifndef SIGNALINGV2CLIENT_H
#define SIGNALINGV2CLIENT_H

#include <QObject>
#include <QString>
#include <QStringList>
#include <QJsonObject>
#include <QTimer>
#include <QByteArray>
#include <memory>
#include <mutex>

#ifdef P2P_ENABLED
#include <rtc/rtc.hpp>
#endif

/**
 * SignalingV2Client — native WebSocket client for Direct Gateway v2 (WSS /ws/signaling).
 *
 * Uses libdatachannel's built-in rtc::WebSocket (zero extra dependencies) and
 * OpenSSL Ed25519 challenge-response authentication matching services/gateway/PROTOCOL.md.
 * Supports automatic failover across ordered signalingUrls[] and a 35s pong watchdog.
 */
class SignalingV2Client : public QObject
{
    Q_OBJECT
public:
    explicit SignalingV2Client(QObject *parent = nullptr);
    ~SignalingV2Client() override;

    void setUrls(const QStringList &urls);
    void setIdentity(const QString &linkId, const QByteArray &ed25519Seed32);
    void setMeta(const QJsonObject &meta);
    void setDiscoverable(bool discoverable);

    QString linkId() const { return m_linkId; }
    bool isRegistered() const { return m_registered; }
    QString activeUrl() const { return m_activeUrl; }

    void start();
    void stop();

    bool sendSignal(const QString &type,
                    const QString &to,
                    const QString &tunnelId,
                    const QJsonValue &payload);
    bool joinRoom(const QString &room, const QJsonObject &meta = QJsonObject());
    bool leaveRoom(const QString &room);

    // Ed25519 helpers (OpenSSL EVP) — also used to persist/derive keypair
    static QByteArray generateEd25519Seed();
    static QByteArray deriveEd25519PublicKey(const QByteArray &seed32);
    static QByteArray signEd25519(const QByteArray &seed32, const QByteArray &message);
    static QString toBase64Url(const QByteArray &raw);
    static QString computePubKeyHash(const QByteArray &pubKey32);

signals:
    void registered(const QString &linkId, const QString &gatewayId);
    void disconnected(const QString &reason);
    void signalReceived(const QString &type,
                        const QString &from,
                        const QString &tunnelId,
                        const QJsonValue &payload);
    void peerOffline(const QString &to, const QString &tunnelId);
    void roomEvent(const QString &type, const QString &room, const QJsonObject &data);

private slots:
    void onHeartbeatTick();
    void onReconnectTick();

private:
    void connectNext();
    void teardownSocket();
    void scheduleReconnect();
    void handleIncomingText(const QString &text);
    bool sendRawText(const std::string &text);

    QStringList m_urls;
    int m_urlIndex = 0;
    QString m_activeUrl;
    QString m_linkId;
    QByteArray m_ed25519Seed;
    QByteArray m_ed25519Pub;
    QJsonObject m_meta;
    bool m_discoverable = true;

    bool m_started = false;
    bool m_registered = false;
    int m_reconnectAttempt = 0;
    qint64 m_lastPongMs = 0;
    int m_heartbeatMs = 25000;

    QTimer m_heartbeatTimer;
    QTimer m_reconnectTimer;

#ifdef P2P_ENABLED
    std::mutex m_wsMutex;
    std::shared_ptr<rtc::WebSocket> m_ws;
    std::shared_ptr<bool> m_alive;
#endif
};

#endif // SIGNALINGV2CLIENT_H
