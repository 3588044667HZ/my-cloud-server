<template>
  <div class="pair-wrap">
    <el-card class="pair-card" shadow="always">
      <h2 class="title">设备配对</h2>
      <p class="sub">配对码请在服务器管理后台 → 设备管理 → 生成配对码 获取</p>
      <el-form @submit.prevent="doPair">
        <el-form-item>
          <el-input
            v-model="code"
            size="large"
            placeholder="例如 AB3K-D9QX"
            maxlength="9"
            autocomplete="off"
            @input="onCodeInput"
            @keyup.enter="doPair"
          />
        </el-form-item>
        <p v-if="code && !codeComplete" class="hint">请输入完整的 8 位配对码（如 AB3K-D9QX）</p>
        <el-form-item>
          <el-input
            v-model="deviceName"
            size="large"
            placeholder="设备名称（便于在管理后台识别）"
            maxlength="32"
            @keyup.enter="doPair"
          />
        </el-form-item>
        <el-button
          type="primary"
          size="large"
          class="pair-btn"
          :loading="loading"
          :disabled="!codeComplete"
          @click="doPair"
        >
          连接
        </el-button>
      </el-form>
      <p v-if="error" class="error">{{ error }}</p>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { getToken, pairDevice } from '../shared/client'

function isMobileUa() {
  const ua = (navigator.userAgent || '').toLowerCase()
  return /mobile|android|iphone|ipad|ipod|harmonyos|windows phone/.test(ua)
}

function defaultDeviceName() {
  return isMobileUa() ? '手机浏览器' : '浏览器'
}

// 规范化：自动大写、仅保留字母数字、每 4 位补连字符、最多 8 位
function formatPairCode(value) {
  const clean = String(value || '').toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 8)
  return clean.length > 4 ? `${clean.slice(0, 4)}-${clean.slice(4)}` : clean
}

const code = ref('')
const deviceName = ref(defaultDeviceName())
const loading = ref(false)
const error = ref('')

const codeComplete = computed(() => /^[A-Z0-9]{4}-[A-Z0-9]{4}$/.test(code.value))

function onCodeInput(val) {
  code.value = formatPairCode(val)
  if (error.value) error.value = ''
}

onMounted(() => {
  // 已配对：直接回聚合页
  if (getToken()) window.location.href = '/'
})

async function doPair() {
  if (!codeComplete.value) {
    error.value = code.value ? '配对码不足 8 位，请检查后重新输入' : '请输入配对码'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const name = deviceName.value.trim() || defaultDeviceName()
    await pairDevice(code.value, name)
    window.location.href = '/'
  } catch (e) {
    const msg = e && e.message ? String(e.message) : ''
    if (/[\u4e00-\u9fa5]/.test(msg)) {
      error.value = msg
    } else if (/failed to fetch|networkerror|load failed|network request failed/i.test(msg)) {
      error.value = '无法连接服务器，请检查网络后重试'
    } else {
      error.value = '配对失败：配对码错误、已过期或已被使用'
    }
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.pair-wrap { height: 100vh; display: flex; align-items: center; justify-content: center; }
.pair-card { width: 400px; padding: 12px 8px; }
.title { text-align: center; margin: 0 0 6px; }
.sub { text-align: center; color: #909399; font-size: 13px; margin: 0 0 20px; }
.hint { color: #e6a23c; font-size: 12px; margin: -10px 0 12px; }
.pair-btn { width: 100%; }
.error { color: #f56c6c; text-align: center; margin-top: 12px; }
</style>
