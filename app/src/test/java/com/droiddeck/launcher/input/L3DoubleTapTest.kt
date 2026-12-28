package com.droiddeck.launcher.input

import android.os.Looper
import android.view.KeyEvent
import java.time.Duration
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE)
class L3DoubleTapTest {
    private val forwarded = mutableListOf<Int>()
    private var toggles = 0
    private val input = L3DoubleTap(320, { forwarded += it.action }, { toggles++ })

    private fun press(action: Int, repeat: Int = 0) = KeyEvent(0L, 0L, action, KeyEvent.KEYCODE_BUTTON_THUMBL, repeat)

    private fun advance(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))

    @Test fun doubleTapTogglesAndSwallowsBothTaps() {
        input.onEvent(press(KeyEvent.ACTION_DOWN))
        input.onEvent(press(KeyEvent.ACTION_UP))
        advance(100)
        input.onEvent(press(KeyEvent.ACTION_DOWN))
        input.onEvent(press(KeyEvent.ACTION_UP))
        advance(1000)
        assertEquals(1, toggles)
        assertEquals(emptyList<Int>(), forwarded)
    }

    @Test fun singleTapIsForwardedAfterTheWindow() {
        input.onEvent(press(KeyEvent.ACTION_DOWN))
        input.onEvent(press(KeyEvent.ACTION_UP))
        advance(319)
        assertEquals(emptyList<Int>(), forwarded)
        advance(1)
        assertEquals(listOf(KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP), forwarded)
        assertEquals(0, toggles)
    }

    @Test fun heldPressForwardsDownAtTheWindowAndUpOnRelease() {
        input.onEvent(press(KeyEvent.ACTION_DOWN))
        advance(320)
        assertEquals(listOf(KeyEvent.ACTION_DOWN), forwarded)
        input.onEvent(press(KeyEvent.ACTION_DOWN, repeat = 1))
        input.onEvent(press(KeyEvent.ACTION_UP))
        assertEquals(listOf(KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP), forwarded)
        assertEquals(0, toggles)
    }

    @Test fun otherKeysPassThrough() {
        val other = KeyEvent(0L, 0L, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_BUTTON_A, 0)
        assertEquals(false, input.onEvent(other))
        assertEquals(emptyList<Int>(), forwarded)
    }
}
