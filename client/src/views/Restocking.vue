<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="loadError" class="error">{{ loadError }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-header">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budget') }}</label>
          <span class="budget-value">{{ formatCurrency(budget, currentCurrency) }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          class="budget-slider"
          type="range"
          min="0"
          :max="budgetMax"
          step="100"
        />
        <div class="budget-scale">
          <span>{{ formatCurrency(0, currentCurrency) }}</span>
          <span>{{ formatCurrency(budgetMax, currentCurrency) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.totalCost') }}</div>
          <div class="stat-value">{{ formatCurrencyWithDecimals(totalCost, currentCurrency, 2) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remainingBudget') }}</div>
          <div class="stat-value">{{ formatCurrencyWithDecimals(remainingBudget, currentCurrency, 2) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.leadTime') }}</div>
          <div class="stat-value">
            {{ orderLeadTime ? t('restocking.leadTimeDays', { days: orderLeadTime }) : '—' }}
          </div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.recommendedItems') }}</div>
          <div class="stat-value">{{ includedItems.length }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedItems') }}</h3>
          <span class="selected-count">{{ t('restocking.itemsSelected', { count: includedItems.length }) }}</span>
        </div>
        <div class="table-container">
          <table class="restock-table">
            <thead>
              <tr>
                <th class="col-include">{{ t('restocking.table.include') }}</th>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in recommendation"
                :key="row.item_sku"
                :class="{ dimmed: row.quantity === 0 }"
              >
                <td class="col-include">
                  <input
                    type="checkbox"
                    :checked="!excludedSkus.includes(row.item_sku)"
                    :aria-label="row.item_sku"
                    @change="toggleItem(row.item_sku)"
                  />
                </td>
                <td><strong>{{ row.item_sku }}</strong></td>
                <td>{{ translateProductName(row.item_name) }}</td>
                <td>
                  <span :class="['badge', trendClass(row.trend)]">{{ t(`trends.${row.trend}`) }}</span>
                </td>
                <td class="num">{{ row.quantity }} / {{ row.shortfall }}</td>
                <td class="num">{{ formatCurrencyWithDecimals(row.unit_cost, currentCurrency, 2) }}</td>
                <td class="num">{{ formatCurrencyWithDecimals(row.lineTotal, currentCurrency, 2) }}</td>
                <td class="num">{{ t('restocking.leadTimeDays', { days: row.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="includedItems.length === 0" class="empty-note">{{ t('restocking.noRecommendations') }}</p>

        <div class="order-actions">
          <div v-if="placedOrder" class="result success-result">
            {{ t('restocking.orderPlaced', { orderNumber: placedOrder.order_number, date: formatDate(placedOrder.expected_delivery) }) }}
            <router-link to="/orders">{{ t('restocking.viewOrders') }}</router-link>
          </div>
          <div v-if="submitError" class="result error-result">{{ submitError }}</div>
          <button
            class="place-order-btn"
            :disabled="includedItems.length === 0 || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

// Lower rank is restocked first: rising demand is the most urgent to cover.
const TREND_RANK = { increasing: 0, stable: 1, decreasing: 2 }

// Round to cents so float drift never lets a total creep past the budget.
const toCents = (amount) => Math.round(amount * 100) / 100

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

    const loading = ref(true)
    const loadError = ref(null)
    const forecasts = ref([])
    const budget = ref(0)
    const excludedSkus = ref([])
    const submitting = ref(false)
    const submitError = ref(null)
    const placedOrder = ref(null)

    // Items with unmet forecasted demand, in restocking priority order.
    const candidates = computed(() => {
      return forecasts.value
        .map(f => ({ ...f, shortfall: Math.max(0, f.forecasted_demand - f.current_demand) }))
        .filter(f => f.shortfall > 0)
        .sort((a, b) => {
          const byTrend = (TREND_RANK[a.trend] ?? 3) - (TREND_RANK[b.trend] ?? 3)
          if (byTrend !== 0) return byTrend
          return b.shortfall * b.unit_cost - a.shortfall * a.unit_cost
        })
    })

    const fullRestockCost = computed(() =>
      candidates.value.reduce((sum, c) => sum + c.shortfall * c.unit_cost, 0)
    )

    // Slider tops out at the cost of covering every shortfall, rounded up to $1,000.
    const budgetMax = computed(() => Math.max(1000, Math.ceil(fullRestockCost.value / 1000) * 1000))

    // Greedy fill: walk candidates in priority order and buy as much of each
    // shortfall as the remaining budget allows. Keep going after a partial fill,
    // because a cheaper item further down may still fit. Unchecked items get 0,
    // which frees their budget for the items after them.
    const recommendation = computed(() => {
      let remaining = budget.value
      return candidates.value.map(c => {
        let quantity = 0
        if (!excludedSkus.value.includes(c.item_sku)) {
          quantity = Math.min(c.shortfall, Math.floor(toCents(remaining) / c.unit_cost))
          // Guard against floor() on a float rounding up past the budget by one unit.
          while (quantity > 0 && toCents(quantity * c.unit_cost) > toCents(remaining)) quantity--
        }
        const lineTotal = toCents(quantity * c.unit_cost)
        remaining = toCents(remaining - lineTotal)
        return { ...c, quantity, lineTotal }
      })
    })

    const includedItems = computed(() => recommendation.value.filter(r => r.quantity > 0))
    const totalCost = computed(() => toCents(includedItems.value.reduce((sum, r) => sum + r.lineTotal, 0)))
    const remainingBudget = computed(() => toCents(budget.value - totalCost.value))
    // The order arrives when its slowest item does.
    const orderLeadTime = computed(() =>
      includedItems.value.reduce((max, r) => Math.max(max, r.lead_time_days), 0)
    )

    const toggleItem = (sku) => {
      excludedSkus.value = excludedSkus.value.includes(sku)
        ? excludedSkus.value.filter(s => s !== sku)
        : [...excludedSkus.value, sku]
    }

    const trendClass = (trend) => ({ increasing: 'danger', stable: 'info', decreasing: 'success' }[trend] || 'info')

    const formatDate = (dateString) => {
      const locale = currentLocale.value === 'ja' ? 'ja-JP' : 'en-US'
      // Parse YYYY-MM-DD as a local date; new Date('YYYY-MM-DD') is UTC and can show the previous day.
      const [y, m, d] = dateString.split('-').map(Number)
      return new Date(y, m - 1, d).toLocaleDateString(locale, { year: 'numeric', month: 'short', day: 'numeric' })
    }

    const loadForecasts = async () => {
      try {
        loading.value = true
        forecasts.value = await api.getDemandForecasts()
        budget.value = Math.round((budgetMax.value * 0.5) / 100) * 100
      } catch (err) {
        loadError.value = 'Failed to load demand forecasts: ' + err.message
      } finally {
        loading.value = false
      }
    }

    const placeOrder = async () => {
      submitting.value = true
      submitError.value = null
      placedOrder.value = null
      try {
        placedOrder.value = await api.createRestockingOrder({
          budget: budget.value,
          items: includedItems.value.map(r => ({ item_sku: r.item_sku, quantity: r.quantity }))
        })
        excludedSkus.value = []
      } catch (err) {
        submitError.value = t('restocking.orderFailed', {
          message: err.response?.data?.detail || err.message
        })
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadForecasts)

    return {
      t,
      currentCurrency,
      translateProductName,
      formatCurrency,
      formatCurrencyWithDecimals,
      loading,
      loadError,
      budget,
      budgetMax,
      excludedSkus,
      recommendation,
      includedItems,
      totalCost,
      remainingBudget,
      orderLeadTime,
      submitting,
      submitError,
      placedOrder,
      toggleItem,
      trendClass,
      formatDate,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-card {
  margin-bottom: 1.5rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-label {
  font-weight: 600;
  color: #0f172a;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
  cursor: pointer;
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  font-size: 0.813rem;
  color: #64748b;
  margin-top: 0.25rem;
}

.selected-count {
  font-size: 0.875rem;
  color: #64748b;
}

.restock-table {
  width: 100%;
}

.restock-table .num {
  text-align: right;
}

.col-include {
  width: 70px;
  text-align: center;
}

.restock-table tr.dimmed td {
  color: #94a3b8;
}

.empty-note {
  color: #64748b;
  padding: 1rem 0 0;
  margin: 0;
}

.order-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 1rem;
  padding-top: 1.25rem;
  border-top: 1px solid #e2e8f0;
  margin-top: 1rem;
}

.result {
  flex: 1;
  padding: 0.75rem 1rem;
  border-radius: 6px;
  font-size: 0.875rem;
}

.success-result {
  background: #f0fdf4;
  color: #166534;
  border: 1px solid #bbf7d0;
}

.success-result a {
  margin-left: 0.5rem;
  color: #2563eb;
  font-weight: 600;
}

.error-result {
  background: #fef2f2;
  color: #991b1b;
  border: 1px solid #fecaca;
}

.place-order-btn {
  background: #0f172a;
  color: #fff;
  border: none;
  border-radius: 6px;
  padding: 0.625rem 1.5rem;
  font-weight: 600;
  font-size: 0.875rem;
  cursor: pointer;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}
</style>
