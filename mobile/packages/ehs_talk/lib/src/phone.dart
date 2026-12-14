import 'package:flutter/foundation.dart';
import 'package:flutter_webrtc/flutter_webrtc.dart' show Helper;
import 'package:sip_ua/sip_ua.dart';

/// The phone: signed in to the box's call server (SIP over WebSocket), placing and taking calls.
/// The voice goes through the box (WebRTC), so it works on a hotspot where devices can't see each other.
class TalkPhone extends ChangeNotifier implements SipUaHelperListener {
  final SIPUAHelper _sip = SIPUAHelper();
  Call? call;
  CallStateEnum? callState;
  bool registered = false;
  bool muted = false;
  bool speaker = false;
  String status = 'Not connected';
  DateTime? connectedAt;
  String? lastEnd;

  /// Called when someone rings this phone (show the call screen).
  void Function(Call call)? onIncoming;

  bool get busy => call != null;
  bool get incoming => call?.direction == Direction.incoming;
  String get remoteNumber => call?.remote_identity ?? '';
  String get remoteName => call?.remote_display_name ?? '';

  Future<void> connect({required String wsUrl, required String host, required String user,
      required String password, required String name}) async {
    final s = UaSettings()
      ..webSocketUrl = wsUrl
      ..transportType = TransportType.WS
      ..uri = 'sip:$user@$host'
      ..host = host
      ..authorizationUser = user
      ..password = password
      ..displayName = name
      ..userAgent = 'EHS Talk app'
      ..dtmfMode = DtmfMode.RFC2833;
    s.webSocketSettings.extraHeaders = {};
    s.webSocketSettings.allowBadCertificate = true; // the box makes its own certificate
    _sip.addSipUaHelperListener(this);
    await _sip.start(s);
  }

  void disconnect() {
    _sip.removeSipUaHelperListener(this);
    _sip.stop();
    registered = false;
    notifyListeners();
  }

  Future<bool> dial(String number) async {
    if (busy) return false;
    return _sip.call(number.replaceAll(RegExp(r'[^\d+]'), ''), voiceOnly: true);
  }

  void answer() {
    final c = call;
    if (c == null) return;
    c.answer(_sip.buildCallOptions(true));
  }

  void hangUp() {
    final c = call;
    if (c == null) return;
    try {
      c.hangup({'status_code': 603});
    } catch (_) {
      call = null;
      notifyListeners();
    }
  }

  void toggleMute() {
    final c = call;
    if (c == null) return;
    muted ? c.unmute(true, false) : c.mute(true, false);
    muted = !muted;
    notifyListeners();
  }

  void toggleSpeaker() {
    speaker = !speaker;
    Helper.setSpeakerphoneOn(speaker);
    notifyListeners();
  }

  void dtmf(String tone) => call?.sendDTMF(tone);

  // ------------------------------------------------------------------ SipUaHelperListener
  @override
  void registrationStateChanged(RegistrationState state) {
    registered = state.state == RegistrationStateEnum.REGISTERED;
    status = switch (state.state) {
      RegistrationStateEnum.REGISTERED => 'Ready for calls',
      RegistrationStateEnum.REGISTRATION_FAILED => 'Calls: could not sign in',
      _ => 'Connecting…',
    };
    notifyListeners();
  }

  @override
  void transportStateChanged(TransportState state) {
    if (state.state == TransportStateEnum.DISCONNECTED) {
      registered = false;
      status = 'Reconnecting…';
      notifyListeners();
    }
  }

  @override
  void callStateChanged(Call c, CallState state) {
    switch (state.state) {
      case CallStateEnum.CALL_INITIATION:
        if (call != null && call!.id != c.id) {
          c.hangup({'status_code': 486}); // already on a call: busy
          return;
        }
        call = c;
        muted = false;
        connectedAt = null;
        lastEnd = null;
        if (c.direction == Direction.incoming) onIncoming?.call(c);
      case CallStateEnum.CONFIRMED:
      case CallStateEnum.ACCEPTED:
        connectedAt ??= DateTime.now();
      case CallStateEnum.ENDED:
      case CallStateEnum.FAILED:
        if (call?.id == c.id) {
          lastEnd = state.cause?.cause ?? (state.state == CallStateEnum.FAILED ? 'Call failed' : null);
          call = null;
          connectedAt = null;
          if (speaker) {
            speaker = false;
            Helper.setSpeakerphoneOn(false);
          }
        }
      default:
        break;
    }
    callState = state.state;
    notifyListeners();
  }

  @override
  void onNewMessage(SIPMessageRequest msg) {}

  @override
  void onNewNotify(Notify ntf) {}

  @override
  void onNewReinvite(ReInvite event) {}

  // onNewInfo (SIP INFO) keeps sip_ua's own empty default.
}
