package com.tradepilot.tradepilot

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/** Android local notifications and a small private preferences store. No network. */
class TradePilotNotifications(private val activity: FlutterActivity) {
    private val manager = activity.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
    private val prefs = activity.getSharedPreferences("tradepilot_notifications_v1", Context.MODE_PRIVATE)
    private val proposalChannel = "tradepilot_paper_proposals_v1"
    private val orderChannel = "tradepilot_paper_orders_v1"

    fun attach(engine: FlutterEngine) {
        createChannels()
        MethodChannel(engine.dartExecutor.binaryMessenger, "tradepilot/notifications_v1")
            .setMethodCallHandler { call, result ->
                try {
                    when (call.method) {
                        "readState" -> result.success(prefs.getString("state", null))
                        "writeState" -> {
                            val data = call.argument<String>("data")
                            if (data == null || data.length > 45000) {
                                result.error("invalid_state", "Invalid local preferences", null)
                            } else {
                                result.success(prefs.edit().putString("state", data).commit())
                            }
                        }
                        "status" -> result.success(status())
                        "requestPermission" -> {
                            if (Build.VERSION.SDK_INT >= 33 &&
                                activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                                activity.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 6221)
                            }
                            // A separate status query observes the user's actual choice.
                            result.success(status())
                        }
                        "show" -> {
                            val tag = call.argument<String>("tag")
                            val kind = call.argument<String>("kind")
                            val title = call.argument<String>("title")
                            val message = call.argument<String>("message")
                            if (tag == null || !Regex("([0-9a-f]{64}|demo)").matches(tag) ||
                                kind == null || (kind != "proposal" && kind != "order") ||
                                title == null || title.isBlank() || title.length > 120 ||
                                message == null || message.isBlank() || message.length > 240) {
                                result.error("invalid_notice", "Invalid local notice", null)
                            } else {
                                result.success(show(tag, kind, title, message))
                            }
                        }
                        else -> result.notImplemented()
                    }
                } catch (_: Exception) {
                    result.error("notification_unavailable", "Android notification unavailable", null)
                }
            }
    }

    private fun createChannels() {
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(NotificationChannel(
                proposalChannel, "Propuestas Paper", NotificationManager.IMPORTANCE_DEFAULT
            ).apply { description = "Propuestas de revisión, no órdenes"; lockscreenVisibility = Notification.VISIBILITY_PRIVATE })
            manager.createNotificationChannel(NotificationChannel(
                orderChannel, "Estados de órdenes Paper", NotificationManager.IMPORTANCE_DEFAULT
            ).apply { description = "Cambios observados en el diario Paper"; lockscreenVisibility = Notification.VISIBILITY_PRIVATE })
        }
    }

    private fun allowed(): Boolean =
        (Build.VERSION.SDK_INT < 33 ||
            activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
        (Build.VERSION.SDK_INT < 24 || manager.areNotificationsEnabled())

    private fun channelAllowed(channel: String): Boolean =
        Build.VERSION.SDK_INT < 26 ||
            manager.getNotificationChannel(channel)?.importance?.let { it != NotificationManager.IMPORTANCE_NONE } == true

    private fun status(): Map<String, Boolean> = mapOf(
        "allowed" to allowed(),
        "proposalAllowed" to (allowed() && channelAllowed(proposalChannel)),
        "orderAllowed" to (allowed() && channelAllowed(orderChannel))
    )

    @Suppress("DEPRECATION")
    private fun builder(channel: String): Notification.Builder =
        if (Build.VERSION.SDK_INT >= 26) Notification.Builder(activity, channel)
        else Notification.Builder(activity)

    private fun show(tag: String, kind: String, title: String, text: String): Boolean {
        val channel = if (kind == "proposal") proposalChannel else orderChannel
        // Double-check at the point of notification; no work when the app loses focus.
        if (!activity.hasWindowFocus() || !allowed() || !channelAllowed(channel)) return false
        val intent = Intent(activity, activity.javaClass)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val pending = PendingIntent.getActivity(activity, 0, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val publicVersion = builder(channel)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("TradePilot Paper")
            .setContentText("Abre TradePilot para consultar el aviso.")
            .build()
        val notification = builder(channel)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(pending)
            .setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .setPublicVersion(publicVersion)
            .setOnlyAlertOnce(true)
            .build()
        manager.notify(tag, 6221, notification)
        // Accepted by NotificationManager; not a confirmation of display or user reading.
        return true
    }
}
