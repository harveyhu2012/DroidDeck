package com.droiddeck.launcher.input

import android.os.Handler
import android.os.Looper
import android.view.KeyEvent

class L3DoubleTap(
    private val windowMs: Long,
    private val forward: (KeyEvent) -> Unit,
    private val onDoubleTap: () -> Unit,
    private val handler: Handler = Handler(Looper.getMainLooper()),
) {
    private var firstDown: KeyEvent? = null
    private var firstUp: KeyEvent? = null
    private var forwarded = false
    private var awaitingSecondUp = false
    private val timeout = Runnable { flush() }

    fun onEvent(event: KeyEvent): Boolean {
        if (event.keyCode != KeyEvent.KEYCODE_BUTTON_THUMBL) return false
        if (event.action == KeyEvent.ACTION_DOWN) {
            if (event.repeatCount > 0 || awaitingSecondUp) return true
            val down = firstDown
            val up = firstUp
            if (down != null && up != null && !forwarded) {
                handler.removeCallbacks(timeout)
                firstDown = null
                firstUp = null
                awaitingSecondUp = true
                onDoubleTap()
                return true
            }
            if (down == null) {
                firstDown = event
                firstUp = null
                forwarded = false
                handler.removeCallbacks(timeout)
                handler.postDelayed(timeout, windowMs)
            }
            return true
        }
        if (event.action == KeyEvent.ACTION_UP) {
            if (awaitingSecondUp) {
                awaitingSecondUp = false
                return true
            }
            val down = firstDown ?: return false
            if (forwarded) {
                firstDown = null
                firstUp = null
                forwarded = false
                forward(event)
                return true
            }
            if (firstUp == null) firstUp = event
            return true
        }
        return true
    }

    private fun flush() {
        val down = firstDown ?: return
        if (forwarded) return
        val up = firstUp
        if (up != null) {
            firstDown = null
            firstUp = null
            forwarded = false
            forward(down)
            forward(up)
        } else {
            forwarded = true
            forward(down)
        }
    }

    fun cancel() {
        handler.removeCallbacks(timeout)
        firstDown = null
        firstUp = null
        forwarded = false
        awaitingSecondUp = false
    }
}
