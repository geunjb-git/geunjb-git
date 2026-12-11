"""11월 할인 고객의 12월 결제 경로와 원본 CSV 행동 지표 비교.

개인별 데이터는 출력하지 않는다. 두 상품 기록 고객은 결제 시각을 검증한 뒤
월간권 갱신 후 연간권 결제 집단으로 따로 분류한다.
"""
import json
import os
from pathlib import Path
import pandas as pd

MASTER_COLUMNS = ['user_id', 'first_payment_date', 'first_paid_amount',
    'first_plan_price', 'has_discount', 'renewed', 'start_content_unique_count',
    'active_days_30', 'user_content_completion_rate(%)', 'total_activity_events_30',
    'days_since_last_activity_day30']
METRICS = {'mean_start_content_unique': 'start_content_unique_count',
    'mean_active_days_30': 'active_days_30',
    'mean_user_completion_pct': 'user_content_completion_rate(%)',
    'mean_activity_events_30': 'total_activity_events_30',
    'mean_days_since_last_activity': 'days_since_last_activity_day30'}
GROUP_LABELS = ['12월 갱신 기록 없음', '월간권만', '연간권만', '월간권 갱신 후 연간권 결제']


def load_tables(data_dir=None):
    root = Path(data_dir or os.environ.get('SUBSCRIPTION_DATA_DIR', 'data'))
    master = pd.read_csv(root / '15920_1개월플랜_분석/plan15920_user_level_data.csv',
                         usecols=MASTER_COLUMNS, dtype={'user_id': 'string'})
    renew = pd.read_csv(root / 'renew_subscription_df.csv',
        usecols=['user_id', 'client_event_time', 'plan.price', 'paid_amount'],
        dtype={'user_id': 'string'})
    for frame in (master, renew):
        frame['user_id'] = frame.user_id.str.strip()
        if frame.user_id.isna().any() or frame.user_id.eq('').any():
            raise ValueError('입력 고객 ID 결측')
    if not master.user_id.is_unique:
        raise ValueError('고객 마스터 ID 중복')
    master['first_payment_date'] = pd.to_datetime(master.first_payment_date, format='mixed', errors='raise')
    renew['client_event_time'] = pd.to_datetime(renew.client_event_time, format='mixed', errors='raise')
    return master, renew


def summarize(master, renew):
    nov = master.loc[master.first_payment_date.ge('2022-11-01') &
        master.first_payment_date.lt('2022-12-01') & master.first_plan_price.eq(15920)].copy()
    cohort = nov.loc[nov.has_discount.eq(1)].copy()
    dec = renew.loc[renew.client_event_time.ge('2022-12-01') &
        renew.client_event_time.lt('2023-01-01') & renew.user_id.isin(cohort.user_id)].copy()
    if dec['plan.price'].isna().any() or not set(dec['plan.price'].unique()) <= {15920, 79200}:
        raise ValueError('상품 정의 재검토 필요')
    monthly = set(dec.loc[dec['plan.price'].eq(15920), 'user_id'])
    annual = set(dec.loc[dec['plan.price'].eq(79200), 'user_id'])
    both, renewed, ids = monthly & annual, monthly | annual, set(cohort.user_id)
    first = dec.groupby(['user_id', 'plan.price']).client_event_time.min().unstack()
    ordered = first.loc[first.index.isin(both)]
    if not (ordered[15920] < ordered[79200]).all():
        raise ValueError('두 상품 기록의 결제 순서가 다른 고객이 있습니다. 경로 이름을 재검토하세요.')
    if cohort[list(METRICS.values())].isna().any().any():
        raise ValueError('행동 지표 결측: 평균 분모 검토 필요')
    if not cohort.loc[cohort.start_content_unique_count.eq(0), 'user_content_completion_rate(%)'].eq(0).all():
        raise ValueError('미시작 고객 완주율 원본 값 검토 필요')
    masks = [ids - renewed, monthly - annual, annual - monthly, both]
    assert sum(map(len, masks)) == len(cohort) and set.union(*masks) == ids
    assert all(a.isdisjoint(b) for i, a in enumerate(masks) for b in masks[i+1:])

    def group_row(label, members):
        g = cohort.loc[cohort.user_id.isin(members)]
        return dict(group=label, users=len(g), **{key: float(g[col].mean()) for key, col in METRICS.items()})

    groups = [group_row(label, members) for label, members in zip(GROUP_LABELS, masks)]
    previous = [group_row('월간권 기록 있음', monthly), group_row('연간권 기록 있음', annual)]
    before_after = []
    for old, new in zip(previous, groups[1:3]):
        for metric in METRICS:
            before_after.append(dict(group=new['group'], metric=metric,
                old_users=old['users'], new_users=new['users'], before=old[metric],
                after=new[metric], delta=new[metric]-old[metric]))
            # 분리 전 평균을 각 집단의 가중평균으로 재현한다.
            reconstructed = (new[metric]*new['users'] + groups[3][metric]*groups[3]['users']) / old['users']
            assert abs(reconstructed-old[metric]) < 1e-9
    comparison = []
    for flag, label in [(0, '정상가 고객'), (1, '할인 고객')]:
        g = nov.loc[nov.has_discount.eq(flag)]
        comparison.append(dict(group=label, users=len(g),
            mean_user_completion_pct=float(g['user_content_completion_rate(%)'].mean()),
            mean_activity_events_30=float(g.total_activity_events_30.mean())))
    discount3960 = cohort.loc[cohort.first_paid_amount.eq(3960)]
    days = discount3960.first_payment_date.dt.day
    period_counts = [int(days.le(10).sum()), int(days.between(11, 20).sum()), int(days.ge(21).sum())]
    timing = dict(discount3960_users=len(discount3960),
        discount3960_first_payment_periods=[dict(period=p, users=n, pct=n/len(discount3960)*100)
            for p, n in zip(['11월 1~10일', '11월 11~20일', '11월 21~30일'], period_counts)],
        discount3960_first_payment_daily={str(k): int(v) for k, v in discount3960.first_payment_date.dt.strftime('%Y-%m-%d').value_counts().sort_index().items()},
        both_first_payment_amounts=[dict(paid_amount=int(p), users=int(n))
            for p, n in cohort.loc[cohort.user_id.isin(both)].first_paid_amount.value_counts().sort_index().items()],
        both_monthly_daily={str(k): int(v) for k, v in ordered[15920].dt.strftime('%Y-%m-%d').value_counts().sort_index().items()},
        both_annual_daily={str(k): int(v) for k, v in ordered[79200].dt.strftime('%Y-%m-%d').value_counts().sort_index().items()},
        monthly_before_annual_users=int((ordered[15920] < ordered[79200]).sum()),
        both_annual_dec25_to_31_users=int(ordered[79200].dt.day.ge(25).sum()))
    rates = [dict(has_discount=int(flag), users=len(g), renewed_in_source_master=int(g.renewed.sum()),
        source_master_renewal_pct=float(g.renewed.mean()*100)) for flag, g in master.groupby('has_discount')]
    n, r, a = len(cohort), len(renewed), len(annual)
    return dict(funnel=[dict(stage='11월 할인 유입', users=n, denominator=n, pct=100.0),
        dict(stage='12월 갱신 기록', users=r, denominator=n, pct=r/n*100),
        dict(stage='연간권 기록', users=a, denominator=r, pct=a/r*100)],
        november_discount_comparison=comparison, groups=groups,
        previous_overlapping_groups=previous, before_after=before_after,
        timing=timing, master_rates=rates,
        metric_basis='Original preprocessed CSV columns; original zero values preserved; no feature window redefinition',
        group_membership='Four disjoint groups; monthly then annual customers kept separately',
        audit=dict(cohort_unique_users=n, december_renewed_users=r, annual_record_users=a,
            monthly_record_users=len(monthly), customers_with_both_dec_plans=len(both),
            both_monthly_before_annual=int((ordered[15920] < ordered[79200]).sum()),
            exclusive_group_total=sum(g['users'] for g in groups),
            partition_disjoint=True, weighted_means_reconciled=True),
        annual_share_of_all_discount_pct=a/n*100)


def save_charts(result, assets_dir='assets'):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    assets = Path(assets_dir)
    assets.mkdir(parents=True, exist_ok=True)
    for font in ['Malgun Gothic', 'AppleGothic', 'NanumGothic']:
        if font in {f.name for f in font_manager.fontManager.ttflist}:
            plt.rcParams['font.family'] = font
            break
    plt.rcParams.update({'axes.unicode_minus': False, 'axes.spines.top': False, 'axes.spines.right': False})
    fig, ax = plt.subplots(figsize=(9, 5), layout='constrained')
    rows = result['funnel']
    bars = ax.bar([r['stage'] for r in rows], [r['users'] for r in rows], color=['#a6b1a4', '#a6b1a4', '#deb46c'], width=.55)
    for b, row in zip(bars, rows):
        ax.text(b.get_x()+b.get_width()/2, row['users']+16, f"{row['users']:,}명", ha='center', fontsize=14)
    ax.set(ylim=(0, 1000), ylabel='고객 수', title='할인 유입 고객의 12월 갱신·연간권 기록')
    ax.text(1.1, 900, f"갱신자 중 {rows[2]['pct']:.1f}%", ha='center', fontsize=15)
    fig.savefig(assets/'discount_cohort_funnel.png', dpi=160)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(9, 5), layout='constrained')
    rows = result['november_discount_comparison']
    bars = ax.bar([f"{r['group']} (n={r['users']})" for r in rows], [r['mean_user_completion_pct'] for r in rows], color=['#a6b1a4', '#deb46c'], width=.5)
    for b, row in zip(bars, rows):
        ax.text(b.get_x()+b.get_width()/2, row['mean_user_completion_pct']+.8, f"{row['mean_user_completion_pct']:.1f}%", ha='center', fontsize=15)
    ax.set(ylim=(0, 40), ylabel='평균 완주율 (%)', title='11월 고객 완주율 비교 · 원본 CSV 정의')
    fig.savefig(assets/'learning_behavior_comparison.png', dpi=160)
    plt.close(fig)
    fig, axes = plt.subplots(1, 3, figsize=(15, 5.5), layout='constrained')
    labels = ['갱신 기록 없음\n429명', '월간권만\n232명', '연간권만\n123명', '월간권 후 연간권\n13명']
    for ax, (key, title) in zip(axes, [('mean_active_days_30', '30일 평균 활동일수 (일)'),
            ('mean_start_content_unique', '평균 시작 콘텐츠 수 (개)'), ('mean_user_completion_pct', '고객별 완주율 평균 (%)')]):
        values = [r[key] for r in result['groups']]
        bars = ax.bar(labels, values, color=['#b6bdc6', '#899ca5', '#d5ad66', '#8877a5'])
        for b, v in zip(bars, values):
            ax.text(b.get_x()+b.get_width()/2, v+max(values)*.03, f'{v:.2f}', ha='center')
        ax.set(title=title, ylim=(0, max(values)*1.23))
        ax.grid(axis='y', alpha=.15)
        ax.set_axisbelow(True)
    fig.suptitle('월간권 갱신 후 연간권 결제 고객 13명을 별도 분류', fontsize=17)
    fig.supxlabel('원본 CSV 정의·미시작 고객 0 유지 / 관찰 평균 차이이며 인과효과를 뜻하지 않음', fontsize=10)
    fig.savefig(assets/'plan_behavior_exclusive.png', dpi=160)
    plt.close(fig)
    fig, axes = plt.subplots(1, 2, figsize=(13, 5), layout='constrained')
    periods = result['timing']['discount3960_first_payment_periods']
    bars = axes[0].bar([p['period'] for p in periods], [p['users'] for p in periods], color=['#c7ccd0', '#a6b1a4', '#deb46c'])
    for b, p in zip(bars, periods):
        axes[0].text(b.get_x()+b.get_width()/2, p['users']+12, f"{p['users']}명 ({p['pct']:.1f}%)", ha='center')
    axes[0].set(title='3,960원 첫 결제자 792명 · 11월 유입 시기', ylim=(0, 680), ylabel='고객 수')
    t = result['timing']
    for key, label, color in [('both_monthly_daily', '월간권 갱신', '#899ca5'), ('both_annual_daily', '연간권 결제', '#8877a5')]:
        counts = t[key]
        days = [int(d[-2:]) for d in counts]
        offset = -.18 if 'monthly' in key else .18
        axes[1].bar([d+offset for d in days], list(counts.values()), width=.36, label=label, color=color)
    axes[1].set(title='두 상품 기록 13명 · 12월 결제 시기', xlabel='12월 일자', ylabel='고객 수', xticks=[10, 15, 20, 25, 30], yticks=[0, 1, 2, 3], ylim=(0, 3.8))
    axes[1].legend(frameon=False)
    fig.savefig(assets/'payment_timing.png', dpi=160)
    plt.close(fig)


def export_aggregates(result, output_dir='.'):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output/'aggregate_results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    pd.DataFrame(result['groups']).to_csv(output/'behavior_means_exclusive_groups.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame(result['before_after']).to_csv(output/'before_after_comparison.csv', index=False, encoding='utf-8-sig')


def main():
    result = summarize(*load_tables())
    export_aggregates(result)
    save_charts(result)
    print(json.dumps(result['audit'], ensure_ascii=False))


if __name__ == '__main__':
    main()
