package com.example.assistant

import android.annotation.SuppressLint
import android.app.Dialog
import android.content.Context
import android.net.Uri
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.WindowManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

/** Create once per logged-in account on the UI thread. Transport returns a cancellation function. */
class AssistantPopup(
    context: Context,
    private val origin: String,
    private val title: String = "Trợ lý",
    private val suggestions: List<String> = emptyList(),
    private val send: (body: JSONObject, complete: (JSONObject?) -> Unit) -> (() -> Unit)
) {
    private val session = UUID.randomUUID().toString()
    private val dialog = Dialog(context, android.R.style.Theme_Material_Light_NoActionBar)
    private var web: WebView? = null
    private var active: String? = null
    private var cancel: (() -> Unit)? = null
    private var destroyed = false

    init {
        val url = Uri.parse(origin)
        require(url.scheme == "https" && url.host != null && url.userInfo == null &&
                origin == "https://${url.authority}")
        require(WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER))
        dialog.setOnCancelListener { close() }
    }

    @SuppressLint("SetJavaScriptEnabled")
    fun open() {
        if (destroyed || dialog.isShowing) return
        if (web == null) {
            val view = WebView(dialog.context)
            web = view
            view.settings.javaScriptEnabled = true
            view.settings.allowFileAccess = false
            view.settings.allowContentAccess = false
            view.settings.mixedContentMode = android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW
            view.webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
            }
            WebViewCompat.addWebMessageListener(view, "assistant", setOf(origin)) { _, message, source, main, _ ->
                if (main && source.toString().trimEnd('/') == origin && !destroyed) {
                    val data = runCatching { JSONObject(message.data ?: "") }.getOrNull()
                    if (data?.optString("channel") == "assistant:1") receive(data)
                }
            }
            dialog.setContentView(view)
            dialog.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
            view.loadUrl("$origin/widget/v1/index.html#native=1")
        }
        dialog.show()
        dialog.window?.setLayout(MATCH_PARENT, MATCH_PARENT)
    }

    fun close() { if (dialog.isShowing) dialog.dismiss() }

    fun destroy() {
        if (destroyed) return
        destroyed = true
        active = null
        cancel?.invoke()
        cancel = null
        close()
        web?.let {
            WebViewCompat.removeWebMessageListener(it, "assistant")
            (it.parent as? android.view.ViewGroup)?.removeView(it)
            it.stopLoading()
            it.destroy()
        }
        web = null
    }

    private fun emit(type: String, id: String = "", payload: JSONObject = JSONObject()) {
        val msg = JSONObject().put("channel", "assistant:1").put("type", type)
            .put("request_id", id).put("payload", payload)
        if (type == "init") msg.put("title", title).put("suggestions", JSONArray(suggestions))
        val literal = JSONObject.quote(msg.toString())
        web?.evaluateJavascript("window.assistantReceive(JSON.parse($literal))", null)
    }

    private fun receive(data: JSONObject) {
        val id = data.optString("request_id")
        val type = data.optString("type")
        when (type) {
            "ready" -> return emit("init")
            "close" -> return close()
            "cancel" -> {
                if (active == id) {
                    active = null
                    cancel?.invoke()
                    cancel = null
                }
                return
            }
            "history", "send" -> Unit
            else -> return
        }
        if (id.length !in 1..96 || active != null) return
        val body = JSONObject().put("session_id", session)
        if (type == "history") body.put("history", true)
        else {
            val text = data.optString("message").trim()
            if (text.length !in 1..4000) return
            body.put("message", text).put("stream", false)
        }
        active = id
        val view = web ?: return
        cancel = send(body) { result ->
            view.post {
                if (active != id || destroyed) return@post
                active = null
                cancel = null
                when {
                    result == null -> emit("error", id)
                    result.optBoolean("denied") -> emit("error", id, result)
                    type == "history" -> emit("history", id, result)
                    else -> {
                        emit("start", id, JSONObject().put("context", result.optString("context")))
                        emit("delta", id, JSONObject().put("text", result.optString("answer")))
                        result.optJSONObject("table")?.let { emit("table", id, it) }
                        emit("done", id)
                    }
                }
            }
        }
    }
}
